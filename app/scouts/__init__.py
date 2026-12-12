from .gmail import GmailScout
from .opportunities import OpportunityScout
from .places import PlacesScout
from .reviews import ReviewScout
from .search import SearchScout

SCOUTS = {s.name: s for s in (SearchScout(), PlacesScout(), ReviewScout(),
                              GmailScout(), OpportunityScout())}
# Social scouts (official APIs only) are registered here; see app/social/.
from ..social import SEARCHABLE  # noqa: E402
SCOUTS.update(SEARCHABLE)
