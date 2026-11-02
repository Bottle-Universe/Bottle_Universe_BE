from ..pipeline import LookupService


class DatabaseLookupService(LookupService):
    """Reuse the response/status rules without building an in-memory catalog."""
    def __init__(self, repository, enricher=None, flavor=None):
        self.repository = repository
        self.enricher = enricher
        self.flavor = flavor

    @property
    def size(self):
        return self.repository.count()

    def _rank(self, extraction):
        return self.repository.rank(extraction)

    def _cache_and_index(self, product):
        try:
            return self.repository.save_web(product)
        except ValueError:
            # Invalid/unsupported provider data must not be persisted or returned as verified.
            return None
