"""Add optional intake text and reviewed salary fields."""
from alembic import op

revision = "0005_intake"
down_revision = "0004_duplicate_receipt"
branch_labels = None
depends_on = None


def upgrade():
    for definition in (
        "intake_raw_text TEXT CHECK(length(intake_raw_text) <= 50000)",
        "salary_min INTEGER CHECK(typeof(salary_min) = 'integer' AND salary_min >= 0)",
        "salary_max INTEGER CHECK(typeof(salary_max) = 'integer' AND salary_max >= 0)",
        "salary_currency TEXT CHECK(salary_currency IN ('CNY','HKD','USD','EUR','GBP','JPY'))",
        "salary_period TEXT CHECK(salary_period IN ('hour','day','month','year'))",
        "salary_months INTEGER CHECK(salary_months BETWEEN 1 AND 24)",
        """salary_type TEXT CHECK(salary_type IN ('range','fixed','lower','upper','negotiable','mixed','unknown'))
           CHECK(salary_min IS NULL OR salary_max IS NULL OR salary_min <= salary_max)
           CHECK((salary_min IS NULL AND salary_max IS NULL) OR salary_currency IS NOT NULL)""",
    ):
        # SQLite CHECK treats NULL as unknown; absent fields remain compatible with old records.
        if definition.startswith(("salary_min ", "salary_max ")):
            name = definition.split()[0]
            definition = definition.replace("CHECK(typeof", f"CHECK({name} IS NULL OR typeof")
        op.execute("ALTER TABLE job ADD COLUMN " + definition)
