"""Opt-in Oracle persistence for fictional three-source practice.

Uses the existing versioned review tables, with a dedicated scope and no outbox.
Never approves all members of a household as a side effect of an applicant edit.
"""
from __future__ import annotations

import threading
import uuid

from ..applicant_samples import BATCH, identity_image
from ..applicant_store import PracticeStore, source_receipt, conflict, review_event, validate_event
from ..three_sources import VERSION, fingerprint, canon
from ..validation import validate_payload
from ..repository import DomainError
from .oracle import OracleRepository
from .review_repository import CloudReviewRepository, _stored_json, _timestamp
from .shared_writer import insert, write_snapshot


class OraclePractice(PracticeStore):
    def __init__(self, factory, driver, config, actor):
        super().__init__(actor, "Oracle Database")
        self.driver = driver
        self.region = config["region"]
        self.scope_id = "practice-" + fingerprint([config["scope_id"], VERSION, BATCH])[:28]
        self.lock = threading.Lock()
        self.repo = CloudReviewRepository(factory, driver, self.scope_id, actor, prior_review_scope_ids=[])
        self.registry = OracleRepository(factory, driver)
        self.scope = dict(scope_id=self.scope_id, max_requests=1,
                          config_sha256=fingerprint([self.scope_id, self.pin, config["database"]["id"]]))

    def job_id(self, ref):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join((self.scope_id, BATCH, ref))))

    def _read(self,cur):
        cur.execute("""select j.job_id,j.case_id,j.version,j.current_extraction_version,d.sha256,
              rr.report_json,r.review_comment,SYS_EXTRACT_UTC(r.reviewed_at),r.reviewer_id,e.payload_json,orig.payload_json
              from kk_owner.kk_jobs j
              join kk_owner.kk_documents d on d.document_id=j.document_id
              left join kk_owner.kk_nik_route_runs rr on j.job_id=rr.job_id
              left join kk_owner.kk_reviews r on j.job_id=r.job_id and r.resulting_version=j.version
              left join kk_owner.kk_extractions e on j.job_id=e.job_id and e.job_version=j.current_extraction_version
              left join kk_owner.kk_extractions orig on j.job_id=orig.job_id and orig.job_version=1
              where j.cloud_scope_id=:scope_key order by j.case_id""",scope_key=self.scope_id)
        out={}
        for jid,case,version,pointer,source,report,comment,stamp,actor,current,original in cur:
            ref=case.removeprefix(BATCH+'-')
            if ref in out or ref not in self.batch or case!=BATCH+'-'+ref or jid!=self.job_id(ref):
                conflict()
            d=self.batch[ref]
            receipt=_stored_json(report,{})
            if (version not in (1,2) or pointer!=version or source.strip()!=d['card_sha']
                    or receipt!=source_receipt(d) or _stored_json(current,{})!=d['kk']
                    or _stored_json(original,{})!=d['kk']):
                conflict()
            event=_stored_json(comment,None) if comment else None
            if version==2:
                if not event or not actor or not stamp:
                    conflict()
                validate_event(event,d,actor)
            elif comment or stamp:
                conflict()
            out[ref]=dict(version=version,source=receipt['source'],event=event,
                          recorded_at=_timestamp(stamp) if stamp else None)
        if out and len(out)!=len(self.batch):
            conflict()
        return out

    def existing(self):
        with self.repo._session() as cn, cn.cursor() as cur:
            return self._read(cur)

    def submit(self,body):
        self.check_batch(body)
        with self.lock:
            self.registry.ensure_scope(self.scope)
            with self.repo._session(write=True) as cn,cn.cursor() as cur:
                if self._read(cur):
                    return {'created':False,'count':len(self.batch)}
                for ref,d in self.batch.items():
                    jid=self.job_id(ref)
                    case=BATCH+'-'+ref
                    docid=str(uuid.uuid5(uuid.UUID(jid),'card'))
                    # The practice server renders the same fictional image on demand.
                    insert(cur,self.driver,'kk_documents',dict(document_id=docid,case_id=case,sha256=d['card_sha'],
                        filename=ref+'.svg',mime_type='image/svg+xml',byte_length=len(identity_image(d['card'])),
                        source_kind='LOCAL_EXPORT',data_region=self.region))
                    insert(cur,self.driver,'kk_jobs',dict(job_id=jid,document_id=docid,case_id=case,
                        idempotency_key=jid,status='NEEDS_REVIEW',processing_mode='oci',schema_version='1.0',
                        model_id='simulated-ktp-offline',version=1,max_attempts=1,cloud_scope_id=self.scope_id))
                    write_snapshot(cur,self.driver,extraction_id=uuid.uuid5(uuid.UUID(jid),'masked-kk').hex,
                        job_id=jid,job_version=1,payload=d['kk'],validation={'issues':validate_payload(d['kk'])},
                        source_kind='MODEL',processing_metadata={'synthetic':True,'reader':VERSION,'model_calls':0})
                    cur.execute("""update kk_owner.kk_jobs set current_extraction_version=1 where job_id=:jid
                        and cloud_scope_id=:s and current_extraction_version is null""",jid=jid,s=self.scope_id)
                    if cur.rowcount!=1:conflict()
                    count=len(d['kk']['members'])
                    held=sum(b['hold'] for b in d['gates'].values())
                    cur.setinputsizes(payload=self.driver.DB_TYPE_CLOB)
                    cur.execute("""insert into kk_owner.kk_nik_route_runs
                        (job_id,job_version,member_count,flagged,cleared,review_count,crop_reads,report_json)
                        values (:jid,1,:cnt,:held,0,:held,0,:payload)""",
                        jid=jid,cnt=count,held=held,payload=canon(source_receipt(d)))
                if len(self._read(cur))!=len(self.batch):conflict()
            return {'created':True,'count':len(self.batch)}

    def review(self,ref,body):
        if ref not in self.batch:
            conflict()
        data=self.batch[ref]
        event=review_event(body,data,self.actor)
        with self.lock:
            old=self.existing().get(ref)
            if not old:conflict()
            if old['event']:
                if old['event']!=event:conflict()
                return {'created':False,'version':old['version']}
            # Applicant review never approves the whole household or edits an extraction.
            try:
                self.repo.review_job(self.job_id(ref),1,'NEEDS_REVIEW',data['kk'],canon(event))
            except DomainError as exc:
                if getattr(exc,'code',None)!='VERSION_CONFLICT':raise
                if self.existing().get(ref,{}).get('event')!=event:raise
                return {'created':False,'version':2}
            check=self.existing()[ref]
            if check['version']!=2 or check['event']!=event:conflict()
            return {'created':True,'version':2}
