"""Import every ORM model so ``Base.metadata`` is complete.

Alembic autogenerate and ``Base.metadata.create_all`` both rely on this module
being imported. Keep it in sync whenever a new module ships.
"""

from app.db.base import Base
from app.modules.ai import service as _ai_service  # noqa: F401
from app.modules.ai_calling import models as _ai_calling_models  # noqa: F401
from app.modules.analytics import service as _analytics_service  # noqa: F401
from app.modules.crm import attribution_models as _crm_attribution_models  # noqa: F401
from app.modules.crm import automation_models as _crm_automation_models  # noqa: F401
from app.modules.crm import forecasting_models as _crm_forecasting_models  # noqa: F401
from app.modules.crm import incentives_models as _crm_incentives_models  # noqa: F401
from app.modules.crm import lifecycle_models as _crm_lifecycle_models  # noqa: F401
from app.modules.crm import models as _crm_models  # noqa: F401
from app.modules.crm import qualification_models as _crm_qualification_models  # noqa: F401
from app.modules.finance import compliance_models as _finance_compliance_models  # noqa: F401
from app.modules.finance import control_service as _finance_control_service  # noqa: F401
from app.modules.finance import models as _finance_models  # noqa: F401
from app.modules.hr import models as _hr_models  # noqa: F401
from app.modules.identity import models as _identity_models  # noqa: F401
from app.modules.integrations import (
    enterprise_models as _enterprise_integration_models,  # noqa: F401
)
from app.modules.integrations import models as _integrations_models  # noqa: F401
from app.modules.inventory import models as _inventory_models  # noqa: F401
from app.modules.marketing import models as _marketing_models  # noqa: F401
from app.modules.pos import models as _pos_models  # noqa: F401
from app.modules.procurement import models as _procurement_models  # noqa: F401
from app.modules.procurement.ocr_models import OCRInvoiceDraft
from app.modules.projects import models as _projects_models  # noqa: F401
from app.modules.sales import models as _sales_models  # noqa: F401
from app.modules.settings import models as _settings_models  # noqa: F401
from app.modules.support import models as _support_models  # noqa: F401
from app.modules.warehouse import models as _warehouse_models  # noqa: F401

__all__ = ["Base", "OCRInvoiceDraft"]
