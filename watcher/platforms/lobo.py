"""One catalog page plus the complete PROPIEDADES data file linked from it."""
from ..onboarding.propiedades import sale_records, script_url
from ..services.site_quality import assess
from .base import Adapter, CrawlResult

BASE = "https://loboinmobiliaria.com"
NAME = "Lobo Inmobiliaria"


class LoboAdapter(Adapter):
    platform = "other"

    def parse_cards(self, html):
        return sale_records(html, self.site.base_url)[0]

    def crawl(self):
        catalog = BASE + "/propiedades.html"
        result = CrawlResult(pages_fetched=1)
        page = self.client.get(catalog)
        if page.status_code != 200:
            result.note = f"Catalog HTTP {page.status_code}"
            return result
        try:
            url = script_url(page.text, catalog, "propiedades.php")
        except ValueError:
            url = None
        if not url:
            result.anomaly = True
            result.note = "Missing or ambiguous catalog script"
            return result
        result.pages_fetched += 1
        response = self.client.get(url)
        if response.status_code != 200:
            result.note = f"Catalog script HTTP {response.status_code}"
            return result
        try:
            listings = self.parse_cards(response.text)
        except (ValueError, TypeError, AttributeError, RecursionError):
            result.anomaly = True
            result.note = "Invalid property catalog"
            return result
        quality = assess(listings, BASE)
        if not quality.ok:
            result.anomaly = True
            result.note = "; ".join(quality.failures)
            return result
        result.listings = listings
        result.complete = True
        return result
