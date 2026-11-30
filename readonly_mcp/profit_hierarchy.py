"""Explicit operating classification; pretax profit is a different subtotal."""
from readonly_mcp.expense_ledger import number, ZERO

OPERATING_CATEGORIES = {'sales','commission','acquiring','logistics','storage',
                        'acceptance','advertising','penalties'}


def operating_result(finance, inputs, gross_profit):
    categories = finance['summary'].get('by_category')
    if categories is None:
        categories = {}
        for row in [*finance['summary']['by_sku'].values(), finance['summary']['unallocated']]:
            for key, value in row['by_category'].items():
                categories[key] = categories.get(key, ZERO) + number(value)
    unknown = sorted(key for key, value in categories.items() if key not in OPERATING_CATEGORIES)
    external = inputs.get('expenses', [])
    complete = not unknown and inputs.get('expenses_complete') is True and all(
        row.get('expense_type') in ('operating','financial','other') for row in external)
    effect = sum((number(value) for key, value in categories.items() if key != 'sales'), ZERO)
    expense = sum((number(row['amount']) for row in external if row.get('expense_type') == 'operating'), ZERO)
    return dict(value=gross_profit+effect-expense if complete and gross_profit is not None else None,
                classification_complete=complete, unclassified_marketplace_categories=unknown,
                unclassified_expense_ids=[r['id'] for r in external if r.get('expense_type') not in ('operating','financial','other')],
                policy='operating_categories_v1', operating_categories=sorted(OPERATING_CATEGORIES))
