"""Track which shipped default each prompt template row was derived from.

Startup sync used to overwrite any prompt whose text differed from the shipped
default, silently reverting tenant customisations on every restart. With the
base sha it can leave customised prompts alone and flag that a newer default
is available.
"""
from alembic import op
import sqlalchemy as sa

revision = '032_prompt_template_default_sha'
down_revision = '031_supplier_cost_evidence'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if 'prompt_templates' not in inspector.get_table_names():
        return
    columns = {column['name'] for column in inspector.get_columns('prompt_templates')}
    if 'based_on_default_sha' not in columns:
        op.add_column('prompt_templates', sa.Column('based_on_default_sha', sa.String(64), nullable=True))


def downgrade():
    op.drop_column('prompt_templates', 'based_on_default_sha')
