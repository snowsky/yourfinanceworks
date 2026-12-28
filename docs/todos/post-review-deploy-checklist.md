# Post-review deploy checklist

What is left after the December 2026 component review and test repair.

## 1. Deploy

- [ ] Deploy `main` (everything from #636 on), then check that all API replicas
      are healthy and the logs show no new errors.

From this deploy on, approval emails go to real people if the organization's
email is switched on: to the approver on submission, to the submitter on a
decision.

## 2. Check on the live site

These passed in a local copy on 2026-12-27, with made-up data:

- [ ] Approve, reject and delegate; a stand-in sees the item and their decision
- [ ] Search and filters in the processed expenses list
- [ ] Report preview, PDF and CSV export, report history
- [ ] Inventory analytics
- [ ] Cookie banner (including on a phone) and cookie settings
- [ ] Client picker on both invoice forms, with the mouse and the keyboard
- [ ] A paid invoice is locked
- [ ] A viewer sees no Approvals link

These could not be tested locally:

- [ ] Submit and approve one test expense; both emails arrive
- [ ] Receipt scanning
- [ ] Search
- [ ] AI assistant, including listing clients

## 3. Small things noticed

- [ ] Expense report selection cards drop the cents (42.50 shows as 42)
- [ ] The tabs on the Approvals page read "expenses" and "invoices" in lower case
- [ ] The delegation page is English only; German, Spanish and French are missing
- [ ] A native speaker should check the German, Spanish and French approval help
      and cookie banner
- [ ] `process_file` in `portfolio_import_service.py` duplicates the import the
      app runs and has no callers; remove it

## 4. To decide

- [ ] Should low-stock alerts include items with no sales in the last 30 days?
      They are left out today.
