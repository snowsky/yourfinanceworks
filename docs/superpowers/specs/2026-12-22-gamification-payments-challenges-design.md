# Gamification: payment points and starter challenges

**Why:** gamification is liked and should reward more of the daily work.

## Design
- Recording a payment (Payments API, or creating an invoice already paid) awards the
  existing 12 points, once per invoice.
- Four challenges install themselves when the challenge list is opened: daily expenses
  for a week, 10 invoices, 50 actions, 10 payments. Receipt and budget challenges wait
  until those actions earn points.
- A challenge not finished within its duration starts over on the next qualifying action.
- Daily challenges count one day per calendar day (UTC).
- Progress is stored as 0-100 and shown as stored.

## Alternatives
- An admin "install challenges" button: needs setup for no benefit.
- Seeding in database initialisation: would also need a backfill for existing databases.
