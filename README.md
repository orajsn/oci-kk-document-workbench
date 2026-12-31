# KK Document Workbench

Review an Indonesian family card (*Kartu Keluarga*, or KK) alongside an identity card (KTP) and an application. The workbench finds the applicant's row, compares five fields and records which values the reviewer changed. The original document readings stay available.

**[Install and run](docs/INSTALLATION.md)** · **[Verify a handover](docs/HANDOVER.md)** · **[Deploy the private OCI workflow](docs/OPERATIONS.md)**

## Try a review locally

Use Python 3.11 or later. The local exercises use the standard library, a browser and fictional records. They make no cloud or model calls.

```sh
git clone https://github.com/orajsn/oci-kk-document-workbench.git
cd oci-kk-document-workbench
python run_local.py --port 8876 --data-dir runtime/practice --reference-dir demo/day-one/reader
```

Open [Verify applicants](http://127.0.0.1:8876/cross) and choose **Process sample applications**. Open **KK-05**. The date of birth on the application differs from both documents. View the sample KTP, select **Correct the application date of birth** and choose **Save correction**. Switch between **Before review** and **Saved result**, then reload the page. The saved decision should still show version 2.

Open **KK-11** next. The form agrees with the extracted data, but the printed date and the reading disagree. The workbench holds the application and keeps the prefill section closed.

## Choose a workflow

| Start here | What to check | What is saved locally |
| --- | --- | --- |
| [Three sources](http://127.0.0.1:8876/cross) | Compare the KTP, KK and application. Correct a form date or record a follow-up. | Original comparison and a versioned decision |
| [Results](http://127.0.0.1:8876/matching/replay) | Filter the current practice batch by outcome. | A read-only view of the same decisions |
| [KK matching](http://127.0.0.1:8876/matching) | Check whether a NIK belongs to the right family member. | A separate history for each member |
| [Batch upload](http://127.0.0.1:8876/) | [Upload two fictional cards](docs/DAY-ONE.md), inspect the printed row and reopen a correction. | Uploaded examples, extractions and review history |

## How a decision is made

1. **Find the applicant.** A unique name and NIK must identify the same member. The engine keeps leading zeros and checks printed row order.
2. **Compare the sources.** The KTP supplies a name, NIK and birth date. The KK also supplies the family card number and relationship to the head of household. A missing or ambiguous field stays visible.
3. **Check the evidence.** Matching text alone cannot clear contradictory image readings. A date encoded in a NIK can prompt a check. It cannot supply a replacement digit.
4. **Record the outcome.** A reviewer can change the form date only when the two document readings and member evidence support it. The decision applies to the applicant. Other household members may still need review.

If a save response is lost, choose **Check save status**. The browser reads the stored version and compares the request identifier. A matching value from another request does not prove that your request succeeded.

## Deployment options

The default server stores practice data in SQLite. The [Oracle practice option](docs/INSTALLATION.md#oracle-practice) stores three-source comparisons and reviewer events in a separate Oracle Database scope. It uses the same fictional cases.

The [private OCI installation](docs/OPERATIONS.md) handles approved documents through a separate operator workflow. Its [review guide](docs/REVIEW-A-BATCH.md) covers uploads, evidence and stored results. The receiving team supplies its own accounts, private endpoints, storage, runtime configuration and approved processing destinations.

```mermaid
flowchart LR
  A[Operator] --> B[API on OCI Compute]
  B --> C[Object Storage]
  B --> D[(Oracle Database)]
  D --> E[Dispatcher]
  E --> F[OCI Queue]
  F --> G[Extraction worker]
  G --> C
  G --> H[OCR and OCI Generative AI]
  G --> D
  D --> I[Member and NIK checks]
  I --> J[Review]
  J --> D
```

The public exercises generate fictional records and sample images. They do not measure OCR accuracy, provision cloud infrastructure or include a hosted customer login. Review the [field tuning guide](docs/TUNING.md), [geometry checks](docs/GEOMETRY.md) and [change history](CHANGELOG.md) before changing a release rule.
