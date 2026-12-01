# Aroha Talent Intelligence

A standalone reporting app for one analyst on a laptop. Next.js serves the dashboard, FastAPI reads the candidate list, and a Podman volume holds the SQLite database. A saved report contains its filters, source snapshot, metrics, and reviewed executive summary. The dashboard, Excel workbook and Playwright PDF read those saved results.

## Run locally

From this directory, run:

```sh
podman compose up --build -d
```

Open **http://127.0.0.1:3000**. Only the frontend publishes a host port. FastAPI and Chromium run in the backend container. This local deployment uses the laptop's access controls.

Use **Refresh live data** once the candidate list is configured. **Explore synthetic demo** explicitly loads fictional records spanning technology, finance and recruitment roles. Every report identifies its source. The dashboard starts the live refresh in the background and polls its status. Live refresh includes records whose `createdAt` falls within the preceding 45 days, inclusive, measured in UTC from refresh start. It reads the newest pages and stops after checking the first page containing an older record. This assumes the portal orders the list newest first by creation time. Missing timestamps or ordering violations on the pages read fail the refresh and preserve the previous snapshot. The API-wide total is pagination metadata; report counts use only the selected window. Older reports keep their original numbers.

To stop the containers and keep saved reports, use `podman compose down`. Recreate the backend after updating its configuration with `podman compose up -d --force-recreate backend`.

## One configuration file

Set these values in **the single project-root `.env`**. Compose passes them to the backend. The frontend uses a private service URL. Both image build contexts exclude environment files.

| Setting | Meaning |
| --- | --- |
| CANDIDATE_API_URL | Captured list endpoint: `https://hrp.aroha.co.in/api/candidates?search=`. The connector adds the pagination parameters on each request. |
| CANDIDATE_API_TOKEN | Bearer token value, without the Bearer prefix. |
| CANDIDATE_API_ITEMS_PATH | The captured portal response uses `candidates`. The local root environment selects this array. Leave empty for a root array. |
| CANDIDATE_API_PAGE_PARAM / CANDIDATE_API_PAGE_SIZE_PARAM | The portal uses `page` and `limit`. |
| CANDIDATE_API_FIRST_PAGE / CANDIDATE_API_PAGE_SIZE | The captured request starts at `1` and requests `5` records per page. The root environment supplies both settings. |
| CANDIDATE_API_TOTAL_PATH / CANDIDATE_API_HAS_NEXT_PATH | Optional paths to an integer total and a boolean next-page flag. Prefer the source's explicit termination and reconciliation fields. Short-page termination is used only when both are absent. |
| CANDIDATE_API_CURRENT_PAGE_PATH / CANDIDATE_API_TOTAL_PAGES_PATH | The portal returns `currentPage` and `totalPages`. The root environment selects both fields and `totalCount` for reconciliation. |
| CANDIDATE_API_SCOPE | Human-readable authorized scope displayed in reports. |
| CANDIDATE_PERSON_ID_CONFIRMED / CANDIDATE_PERSON_ID_FIELD | Set `true` and the API's documented stable person-ID field after verification. Otherwise the report counts candidate records. |
| CANDIDATE_SALARY_UNIT / CANDIDATE_SALARY_PAY_BASIS | Verified source unit (`annual_inr`, `annual_lakh_inr` or `monthly_inr`) and basis (e.g. `total`). Unknown units and basis produce missing salary values. |
| CANDIDATE_INDUSTRY_APPROVED / CANDIDATE_DEPARTMENT_APPROVED | Enable each dimension with `true` after verifying coverage. |
| LLM_BASE_URL / LLM_MODEL / LLM_API_KEY | OpenAI-compatible base URL, model name and optional key. With an empty model name, the backend uses the sole model returned by the endpoint’s `/models` catalog. If several models are available, set the desired ID explicitly. From inside Podman, a service on the host generally uses `host.containers.internal` when reachable. |
 
The portal browser capture shows a GET request with numeric page parameters. Totals come from each refresh. Retention and the scope of exported aggregates should be agreed before sharing client reports. In this POC, a change in API credentials or authorized scope hides live reports created under the preceding scope.

## Analyst workflow

1. Refresh live data. Check the source label, timestamp and input record count.
2. Review the all-role overview and designation table. Open **Edit filters** to drill into a role, city, experience range, skills or qualifications.
3. Optionally describe a cohort and review the suggested criteria before applying them. FastAPI calculates every number. If the model is unavailable, use the manual filters and template summary.
4. Enter a target date to count recent candidate confirmations of joining by that date. The default confirmation window is 30 days and can be shortened. Notice periods appear separately.
5. Review the executive summary, save any edits, and download PDF or Excel. Figures with fewer than ten valid salary observations are suppressed. Additional cells may be suppressed in a breakdown.
6. Reopen the snapshot in **Saved reports** after restarting the containers. For live acceptance, reconcile the count, median CTC and paired hike for a selected role against source observations, then compare the printed layout to the 24-page reference.

## Development checks

With Python 3.13 and uv, install dependencies in `backend` using `uv sync`. From the project root run `backend/.venv/bin/python -m pytest backend/tests`. For the PDF test, install the backend's Node dependencies with `npm ci --prefix backend` and set `CHROMIUM_PATH` to a local Chromium binary, or install the Playwright Chromium revision for that package. The backend container includes its own printer dependencies.

Build the frontend with `npm ci --prefix frontend` followed by `npm run build --prefix frontend`. Use the Podman build above to verify the full runtime. The live intake, model endpoint and PDF layout need a laptop run with the configured endpoints. External salary benchmarks and vacancy or funnel metrics are outside this POC.
