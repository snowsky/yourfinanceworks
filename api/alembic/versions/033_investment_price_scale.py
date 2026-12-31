"""Keep more than two decimals in holding prices.

Fund prices are quoted to four decimals and some securities trade below one
cent; two decimals rounded those, in the worst case to zero.
"""
from alembic import op
import sqlalchemy as sa

revision = '033_investment_price_scale'
down_revision = '032_prompt_template_default_sha'
branch_labels = None
depends_on = None

COLUMNS = ('current_price', 'imported_price')


def _resize(old, new):
    if 'investment_holdings' not in sa.inspect(op.get_bind()).get_table_names():
        return
    with op.batch_alter_table('investment_holdings') as batch:
        for column in COLUMNS:
            batch.alter_column(column, existing_type=old, type_=new, existing_nullable=True)


def upgrade():
    _resize(sa.Numeric(18, 2), sa.Numeric(22, 6))


def downgrade():
    _resize(sa.Numeric(22, 6), sa.Numeric(18, 2))
