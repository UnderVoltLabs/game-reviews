---
version: alpha
name: Undervolt Review
description: Site perso de reviews de jeux vidéo. Esthétique « lignes de lumière » à la Tron (sans en reprendre la marque) - noir profond, cyan lumineux, grille, coins coupés. Mascotte - le chat du propriétaire en pixel art.
colors:
  bg: "#000308"            # noir profond
  panel: "#02070D"         # intérieur des panneaux
  slot: "#061420"          # emplacements d'images
  line-idle: "#1C6E8C"     # contour des panneaux au repos
  line-dim: "#0B2A3A"      # séparateurs, piste vide des anneaux de note
  text: "#EFFFFF"          # blanc lumineux
  text-soft: "#A9D8E6"     # texte secondaire
  muted: "#5E8CA6"         # métadonnées
  cyan: "#4DF3FF"          # la lumière : contours actifs, grille, liens, bouton, notes
  blue: "#1E90FF"          # halo lointain autour du cyan
  ice: "#8FB7FF"           # points faibles
typography:
  display:
    fontFamily: Michroma
    fontSize: 96px
    fontWeight: 400
    lineHeight: 1.1
    letterSpacing: 0.06em
  h2:
    fontFamily: Michroma
    fontSize: 24px
    fontWeight: 400
    lineHeight: 1.3
  game-title:
    fontFamily: Michroma
    fontSize: 17px
    fontWeight: 400
    lineHeight: 1.3
  body:
    fontFamily: Barlow
    fontSize: 18px
    fontWeight: 400
    lineHeight: 1.6
rounded:
  none: 0px
  disc: 9999px
spacing:
  sm: 8px
  md: 16px
  lg: 32px
  xl: 80px
motion:
  hum:
    duration: 6s
    easing: linear
  grid-run:
    duration: 1.4s
    easing: linear
  light-trail:
    duration: 3.8s
    easing: cubic-bezier(0.7, 0, 0.3, 1)
components:
  panel:
    background: "{colors.panel}"
    border: "{colors.line-idle}"
    border-active: "{colors.cyan}"
    corner-cut: 18px
  score-disc:
    track: "{colors.line-dim}"
    fill: "{colors.cyan}"
    rounded: "{rounded.disc}"
  button-primary:
    background: "{colors.cyan}"
    color: "{colors.bg}"
    corner-cut: 12px
---

## Ambiance
Un monde numérique : noir profond, et la seule lumière vient de fines lignes cyan qui tracent les contours. Fond de page avec une grille HUD très discrète. Couleurs froides uniquement.

## Où va chaque chose
- **Accueil** : titre « Undervolt Review » en Michroma, blanc avec halo cyan puis bleu, qui bourdonne légèrement. Dessous, l'horizon blanc lumineux et une grille cyan en perspective qui défile vers l'avant. Deux traînées de lumière traversent la grille. Le chat pixel art, en contour cyan, est assis sur l'horizon.
- **Fiches de jeu** : panneaux à coins coupés (45°), contour fin `line-idle` qui devient cyan lumineux au survol ou au focus. Jaquette ScreenScraper en grand.
- **Note** : un **disque lumineux** (anneau cyan rempli selon la note sur 10) avec le chiffre au centre.
- **Review à la une** : grand panneau à coins coupés, bouton cyan plein aux coins coupés.
- **Filtres** : onglets texte, l'actif souligné et lumineux.

## Typo
Michroma (large, technique) pour le titre, les titres de section et les noms de jeux. Barlow pour le texte. Jamais Michroma pour un paragraphe.

## Lisibilité
- Texte courant blanc ou `text-soft`, jamais en cyan sur plus d'une ligne. Contraste WCAG AA partout.
- Titre fluide (`clamp`), panneaux en une colonne sur mobile.
- `prefers-reduced-motion` : grille fixe, pas de traînées, pas de bourdonnement.

## Interdits
- Pas de couleurs chaudes (orange, rose, rouge), pas de retrowave (soleil, montagnes, chrome).
- Pas de clichés d'arcade (Insert coin, Press start, high scores), pas de police pixel pour le texte.
- Pas de coins arrondis (sauf le disque de note), pas d'ombres grises, pas de glassmorphism.
- Pas de logo, de police ou d'élément graphique repris d'un film ou d'un jeu existant : on reprend l'esthétique, pas la marque. Pas d'Orbitron, d'Inter ni d'emojis comme icônes.
- Le cyan reste sur les lignes, les contours, les notes et les actions : jamais sur les paragraphes.
