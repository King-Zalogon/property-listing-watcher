"""Seed the v1 site (Hakim / Tokko) and the v1 search criteria. Idempotent."""
from django.core.management.base import BaseCommand

from watcher.models import (
    Currency,
    Operation,
    Platform,
    SearchCriteria,
    Site,
    SiteHealth,
)


class Command(BaseCommand):
    help = "Seed the Hakim site and v1 Villa Urquiza search criteria."

    def handle(self, *args, **options):
        site, created = Site.objects.get_or_create(
            base_url="https://www.hakimprop.com.ar",
            defaults={
                "name": "Hakim Propiedades",
                "platform": Platform.TOKKO,
                "enabled": True,
            },
        )
        SiteHealth.objects.get_or_create(site=site)
        self.stdout.write(
            self.style.SUCCESS(f"Site {'created' if created else 'exists'}: {site.name}")
        )

        mandia, m_created = Site.objects.get_or_create(
            base_url="https://mandiapropiedades.com",
            defaults={
                "name": "Mandia Propiedades",
                "platform": Platform.PIXEL,
                "enabled": True,
                # Pixel listing index is /listing?user_id={id}&purpose=sale
                "site_config": {"user_id": "600"},
            },
        )
        SiteHealth.objects.get_or_create(site=mandia)
        self.stdout.write(
            self.style.SUCCESS(
                f"Site {'created' if m_created else 'exists'}: {mandia.name}"
            )
        )

        criteria, c_created = SearchCriteria.objects.get_or_create(
            name="Villa Urquiza — venta USD 45–80k",
            defaults={
                "enabled": True,
                "neighborhoods": ["Villa Urquiza"],
                "operation_type": Operation.SALE,
                "price_currency": Currency.USD,
                "price_min": 45000,
                "price_max": 80000,
                "m2_min": 35,
            },
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Criteria {'created' if c_created else 'exists'}: {criteria.name}"
            )
        )
