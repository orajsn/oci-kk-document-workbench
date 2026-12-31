# Install KK Document Workbench

Choose the installation that matches the task.

| Task | Entry point | Requirements |
| --- | --- | --- |
| Walk through applicant and NIK review | [Local practice](#local-practice) | Python 3.11 or later and a current browser |
| Save three-source practice decisions in Oracle | [Oracle practice](#oracle-practice) | The local prerequisites, an approved private test database, schema, wallet and Oracle driver |
| Process approved documents with OCR and OCI Generative AI | [Private OCI operations](OPERATIONS.md) | The receiving team's OCI resources, access controls and approved processing configuration |

## Local practice

Use the `main` branch for the three-source module. Earlier release archives cover the upload and NIK workflows available at their release date.

```sh
git clone --branch main --depth 1 https://github.com/orajsn/oci-kk-document-workbench.git
cd oci-kk-document-workbench
git rev-parse --short HEAD
python --version
python run_local.py --port 8876 --data-dir runtime/practice --reference-dir demo/day-one/reader
```

Use `py -3` on Windows or `python3` on macOS or Linux if needed. Run every command from the directory containing `run_local.py`. The example uses port 8876 on the loopback interface. Keep the terminal open while you work. A local run requires no OCI account, wallet, model or package installation.

1. Open [the health endpoint](http://127.0.0.1:8876/api/health). Look for `"status": "ok"`, `"local_only": true` and `"live_oci_enabled": false`.
2. Open [three-source practice](http://127.0.0.1:8876/cross). Choose **Process sample applications** once. A new workspace displays twelve fictional cases. An existing workspace reopens the saved batch.
3. Select **KK-05**. Choose **View sample KTP** and compare the date of birth with the KK and the form. The form contains a deliberate discrepancy. Close the preview, choose **Correct the application date of birth**, then **Save correction**.
4. Select **Before review**, then **Saved result**. The original form value stays in the history. Use **Open in new tab** and check for version 2.
5. Open [KK-11](http://127.0.0.1:8876/cross?case=KK-11). The form matches the extracted text but the printed date does not. The case must remain on hold, with no prefill available.
6. Open [Results](http://127.0.0.1:8876/matching/replay) to check the current batch. Stop the process with Ctrl+C, run the same start command and reopen [KK-05](http://127.0.0.1:8876/cross?case=KK-05). Confirm that the original comparison and saved correction are both available.

The three-source exercise uses generated identity slips and simulated reader observations. No real KTP or KK image is required. For a new run use another directory, for example `--data-dir runtime/practice-2`. Keep the existing directory if you need its history.

### Check member ownership

Open [KK matching](http://127.0.0.1:8876/matching). Choose **Start practice**, leave all examples selected and process them. Open **APP-002**. Two NIKs were assigned to the wrong members. For each row, choose **Correct NIK**, type the number shown on the printed sample and choose **Save correction**. Keep every leading zero.

After the first correction, the application stays on hold because the number still appears on another row. After both corrections the applicant can match. Reload and check the record again. In **APP-003** the applicant's date conflicts with the form. Recording a follow-up keeps the application on hold.

For a file-based batch, follow the [two-card exercise](DAY-ONE.md). It uses the two PNGs in `demo/day-one/` and the recorded reader data selected by the start command.

### Local data and recovery

| File in the selected data directory | Contents |
| --- | --- |
| `applicant-practice.sqlite3` | Initial three-source comparisons and applicant decisions |
| `pair-practice.sqlite3` | Application-to-KK comparisons and NIK review events |
| `pilot.sqlite3` and `images/` | Local upload jobs, source files and review history |

If the connection drops during a save, choose **Check save status**. This reads the current receipt. An identical value in a newer version can come from another request. Check the recorded version and request status before taking another action.

| Symptom | What to do |
| --- | --- |
| No three-source link | Verify that the checkout contains `web/cross.html` and that you started this checkout. Open `/cross` directly. |
| Port already in use | Pick another unused port and use it in the command and URLs. Browser storage is specific to each origin. |
| Browser reports missing site storage | Allow site storage for the loopback origin and use a browser with Web Locks support. Preserve pending receipt references while a save is unresolved. |
| Older practice files no longer match the current sample set | Retain the old runtime directory with its original code revision. Use a new directory for the new build. |
| Review data disappears after restart | Check the working directory, port and `--data-dir`. Return to the original directory before submitting anything again. |

## Oracle practice

This option connects **only the three-source exercise** to Oracle Database. Two-source practice and local uploads still use SQLite. The application uses the existing job, extraction, routing and review tables and a separate practice scope. The exercise does not enqueue documents for processing.

1. Use a private, non-production Oracle database prepared by the DBA. Follow [Prepare the VM and database](OPERATIONS.md#prepare-the-vm-and-database) through the review and router grants. Do not rerun schema creation over existing tables.
2. On a host that can reach the approved private endpoint, create a dedicated environment. The included database adapter checks the Batam region, private address, runtime user and wallet settings.

```sh
python -m venv .venv
```

Activate it with `.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in a POSIX shell. Install the operator dependencies inside it.

```sh
python -m pip install -r kkpilot/cloud/requirements.operator.txt
```

3. Copy [the configuration template](oracle-practice.example.json) to a protected directory **outside the checkout**. Supply the test database identifier, private host, service name and a unique, stable exercise scope. Set `private_endpoint_verified` only after confirming the endpoint. Leave the three environment-variable names in the file. Provide the runtime password, wallet directory and wallet password through the receiving team's secret-management process.
4. Replace the sample path and reviewer below. The first command checks the configuration structure offline. The second opens the local interface with the database adapter enabled.

```sh
python run_oracle_practice.py --config /secure/kk/practice.json --reviewer training-operator
python run_oracle_practice.py --config /secure/kk/practice.json --reviewer training-operator --execute
```

Open [Oracle practice](http://127.0.0.1:8877/cross). Verify that the storage label says **Oracle Database**. Processing the practice batch writes simulated sources and comparison receipts. A review appends a new version. Repeat the KK-05 check above with port 8877 and restart with the same configuration. The configured reviewer identifies the operator running this private instance. The launcher does not provide multi-user authentication.

The applicant decision is separate from approval of the household. For a database-side check, have the DBA filter `KK_OWNER.KK_JOBS` by the **Oracle practice scope** printed at startup. The launcher derives this from the configured scope name, policy version and batch. Use that printed value for the query and join `KK_REVIEWS` on `job_id`. Check the transition from version 1 to 2 and confirm a single event for the case. Do not use a production queue or publish the loopback listener.

## Tests

The main practice flow can be tested without optional packages.

```sh
python -m unittest discover -s tests -p "test_three_sources.py"
python -m unittest discover -s tests -p "test_pair_practice.py"
```

For the complete Python suite, install the image-test requirements inside a virtual environment.

```sh
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests
```

For optional browser tests, use Node.js with Playwright and Chromium available. In a disposable copy you can prepare them with the following commands.

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
node tests/applicant-browser.cjs
node tests/recovery-browser.cjs
```

The first test starts its own loopback server with a temporary data directory and checks the saved results after restart. Set `PYTHON` if the Python command is different. Set `CHROMIUM_PATH` to use an existing browser executable. The recovery suite intercepts all requests in memory and checks that a lost response does not trigger another submission. Neither browser test needs Oracle access.
