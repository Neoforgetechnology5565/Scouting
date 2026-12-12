from .gmail import GmailScout
from .opportunities import OpportunityScout
from .places import PlacesScout
from .reviews import ReviewScout
from .search import SearchScout

SCOUTS = {s.name: s for s in (SearchScout(), PlacesScout(), ReviewScout(),
                              GmailScout(), OpportunityScout())}
# Social (Facebook/Instagram/LinkedIn): no unrestricted scraping. Add leads you find
# there with POST /api/leads, or integrate an official/partner API as a new Scout.
