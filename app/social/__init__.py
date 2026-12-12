"""Social media connectors.

Foundation for every social platform: each one has a credential set (managed on the Admin page),
a connection test, and, where the platform's OFFICIAL API allows searching public posts, a scout
that turns posts asking for services into leads. LinkedIn, Facebook, Instagram and TikTok do not
offer public prospect search, so their connectors only store and verify the credential for now
(posting/inbox features can be built on top); leads from them are added with Import or Add lead.
No scraping, no automated messaging.
"""
from .connectors import SOCIAL, SEARCHABLE

__all__ = ["SOCIAL", "SEARCHABLE"]
