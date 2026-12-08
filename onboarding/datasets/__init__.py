"""Dataset modules. To add a dataset: create onboarding/datasets/<key>.py and add ONE import line below.

Order here does not matter (the engine orders by depends_on), but keep it tidy.
"""
from . import academic_year  # noqa: F401
from . import classes_sections  # noqa: F401
from . import subjects  # noqa: F401
from . import holidays  # noqa: F401
from . import rooms  # noqa: F401
from . import departments_designations  # noqa: F401
from . import exam_types_grading  # noqa: F401
from . import fee_heads  # noqa: F401
from . import fee_structures  # noqa: F401
from . import leave_types_policies  # noqa: F401
from . import staff  # noqa: F401
from . import students  # noqa: F401
from . import parents  # noqa: F401
from . import library_books  # noqa: F401
from . import inventory_items  # noqa: F401
