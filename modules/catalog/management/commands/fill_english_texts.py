"""Fill the English synopsis and genre names of games imported before the English version."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from modules.catalog import services
from modules.catalog.client import ScreenScraperError
from modules.games import services as games_services


class Command(BaseCommand):
    """Fetch each imported game's texts from ScreenScraper (no media) and fill what is missing."""

    help = "Fill the missing English synopses and genre names from ScreenScraper (no media)."

    def handle(self, *args: Any, **options: Any) -> None:
        """Process every imported game, one API call each; never overwrite an English text."""
        if not services.is_enabled():
            raise CommandError("ScreenScraper is not configured (SCREENSCRAPER_* settings).")
        game_ids = games_services.list_imported_game_ids()
        failed = 0
        for game_id in game_ids:
            title = games_services.get_game_detail(game_id).title
            try:
                result = services.fill_english_texts(game_id=game_id)
            except ScreenScraperError as error:
                failed += 1
                self.stderr.write(f"{title}: failed ({error})")
                continue
            if result.synopsis_stored:
                synopsis = "English synopsis stored"
            elif result.has_english_synopsis:
                synopsis = "English synopsis already set, kept"
            else:
                synopsis = "no English synopsis on ScreenScraper"
            self.stdout.write(f"{title}: {synopsis}; {result.genre_count} English genre name(s)")
        self.stdout.write(f"Done: {len(game_ids) - failed} game(s), {failed} failure(s).")
