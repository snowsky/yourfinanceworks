# Reports UI

`ui/src/pages/Reports.tsx` has three tabs: **Generate**, **History** and
**Templates** (`?tab=history`, `?tab=templates`).

## Current state

| Area | Backend route | API client | UI component |
|------|--------------|------------|--------------|
| Report types | `GET /reports/types` | `reportApi.getReportTypes` (normalized) | `ReportTypeSelector` |
| Generate and preview | `POST /reports/generate`, `POST /reports/preview` | `reportApi.generateReport`, `reportApi.previewReport` | `ReportDetail` page (`/reports/:type`) |
| Download a generated file | `GET /reports/download/{id}` (409 while generating) | `downloadReportWhenReady` | `ReportDetail`, `ReportHistory`, `TemplateGenerateDialog` |
| Report history | `GET /reports/history` | `reportApi.getHistory` | `ReportHistory` |
| Delete a report | `DELETE /reports/history/{id}` | `reportApi.deleteReport` | `ReportHistory` |
| Templates | `GET/POST/PUT/DELETE /reports/templates` | `reportApi.*Template*` | `TemplateManager`, `TemplateForm` |
| Generate from a template | `POST /reports/generate` (applies the template's columns) | `reportApi.generateReport` | `TemplateGenerateDialog` |
| Accounting / tax export | `GET /accounting-export/*` | `downloadCsvExport` | `AccountingTaxExport` page |

## Not built yet

These are listed with their requirements in
`docs/todos/rebuild-ideas-from-removed-code.md`:

- scheduled reports (the `scheduled_reports` table is still there);
- sharing a generated report through record share links;
- "Run again" on a History row.

The admin endpoints `GET /reports/storage/stats`, `POST /reports/cleanup/expired`
and `POST /reports/cleanup/orphaned` have no UI. Nothing runs the cleanup
automatically yet.
