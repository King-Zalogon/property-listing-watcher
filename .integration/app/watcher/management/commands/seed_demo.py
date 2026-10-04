"""Fill a throwaway database with demo data for UI screenshots / review.

Refuses to touch the real database: set PW_DB_PATH to another SQLite file
(``screenshot_ui`` does this for you) or pass --force.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from watcher.devtools.demo_data import (
    DEMO_PASSWORD,
    DEMO_USER,
    build_demo_data,
    create_demo_user,
)
from watcher.models import Site


class Command(BaseCommand):
    help = "Seed demo data into a throwaway DB (PW_DB_PATH) for screenshots."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true",
                            help="Seed even if the DB is the default db.sqlite3.")
        parser.add_argument("--empty", action="store_true",
                            help="Only create the demo login (for empty-state screenshots).")

    def handle(self, *args, **options):
        db_name = str(settings.DATABASES["default"]["NAME"])
        default_db = str(settings.BASE_DIR / "db.sqlite3")
        if db_name == default_db and not options["force"]:
            raise CommandError(
                "Refusing to seed demo data into the real database "
                f"({db_name}). Set PW_DB_PATH to a throwaway file.")
        if Site.objects.exists():
            raise CommandError("Database is not empty; seed_demo needs a fresh DB.")
        if options["empty"]:
            create_demo_user()
        else:
            build_demo_data()
        self.stdout.write(self.style.SUCCESS(
            f"Demo data seeded. Log in as {DEMO_USER}/{DEMO_PASSWORD}."))
