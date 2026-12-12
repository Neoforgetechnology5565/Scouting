class Scout:
    """A scout turns (category, search terms, market) into raw leads.

    Each lead is a dict: title, url, snippet, company?, contact?.
    Scouts must use official APIs / public feeds only and must not
    be run without their credentials (configured() -> False skips them).
    """
    name = "base"

    def configured(self) -> bool:
        return True

    def search(self, category: str, terms: list[str], market: str) -> list[dict]:
        raise NotImplementedError
