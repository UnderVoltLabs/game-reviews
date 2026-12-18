"""Forms of the catalog admin pages."""

from django import forms


class SearchForm(forms.Form):
    """Search of a game by name, optionally restricted to one system."""

    nom = forms.CharField(label="Nom du jeu", min_length=2, max_length=100)
    systeme = forms.IntegerField(label="Système", required=False, min_value=1)


class ImportForm(forms.Form):
    """Import of one ScreenScraper game."""

    screenscraper_id = forms.IntegerField(min_value=1)
    system_id = forms.IntegerField(required=False, min_value=1)
