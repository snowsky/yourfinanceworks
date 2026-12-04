def filter_pending_expenses(enriched_approvals, search, category, min_amount, max_amount, sort_by, sort_order, offset, limit):
    if search:
        term = search.casefold()
        enriched_approvals = [a for a in enriched_approvals if any(term in str((a["expense"] or {}).get(key) or "").casefold() for key in ("vendor", "category", "notes"))]
    if category:
        enriched_approvals = [a for a in enriched_approvals if category.casefold() in str((a["expense"] or {}).get("category") or "").casefold()]
    if min_amount is not None:
        enriched_approvals = [a for a in enriched_approvals if a["expense"] and a["expense"]["amount"] >= min_amount]
    if max_amount is not None:
        enriched_approvals = [a for a in enriched_approvals if a["expense"] and a["expense"]["amount"] <= max_amount]
    if sort_by not in {"submitted_at", "amount", "category", "vendor"} or sort_order not in {"asc", "desc"}:
        raise ValueError("Invalid sort")
    def sort_key(a):
        value = a["submitted_at"] if sort_by == "submitted_at" else (a["expense"] or {}).get(sort_by)
        return (value is None, value if sort_by == "amount" else str(value or "").casefold())
    enriched_approvals.sort(key=sort_key, reverse=sort_order == "desc")
    total = len(enriched_approvals)
    return enriched_approvals[offset or 0:][:limit], total
