---
version: alpha
name: Undervolt Review
description: Site perso de reviews de jeux vidéo. Esthétique « architecture hardware » - le site vu comme une carte mère (pistes de circuit, puces, CPU, GPU) tracée en lignes de lumière néon à la Tron (sans en reprendre la marque), avec une légère touche rétro de terminal. Noir profond, un seul néon cyan très lumineux, coins coupés. Mascotte - le chat du propriétaire en pixel art.
colors:
  bg: "#000308"            # noir profond
  panel: "#02070D"         # intérieur des panneaux
  slot: "#061420"          # emplacements d'images
  line-idle: "#1C6E8C"     # contour des panneaux au repos
  line-dim: "#0B2A3A"      # séparateurs, piste vide des anneaux de note
  trace: "#071C27"         # pistes de circuit du fond de page (assez sombre pour garder 4,5:1 sous le texte `muted`)
  text: "#EFFFFF"          # blanc lumineux
  text-soft: "#A9D8E6"     # texte secondaire
  muted: "#5E8CA6"         # métadonnées
  cyan: "#4DF3FF"          # le seul néon : contours actifs, grille, liens, bouton, notes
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
  label:
    fontFamily: Share Tech Mono
    fontSize: 13.5px
    fontWeight: 400
    lineHeight: 1.4
    letterSpacing: 0.08em
    textTransform: uppercase
rounded:
  none: 0px
  disc: 9999px
spacing:
  sm: 8px
  md: 16px
  lg: 32px
  xl: 80px
glow:
  near: "0 0 6px cyan 90%"
  mid: "0 0 18px cyan 60%"
  far: "0 0 44px blue 50%"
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
Le site est une carte mère vue de dessus, dans le noir. Les panneaux sont des composants (puces, slots), le fond est parcouru de pistes de circuit, et la seule lumière est un néon cyan intense qui trace les contours, comme si le courant passait dedans. Touche rétro légère : les étiquettes et métadonnées sont écrites en police monospace, comme la sérigraphie d'un PCB ou un vieux terminal. Couleurs froides uniquement, un seul néon.

## Où va chaque chose
- **Fond de page** : pistes de circuit imprimé très discrètes (couleur `trace`) : segments droits et coudes à 45°, pastilles carrées aux extrémités. Elles ne s'animent pas et ne passent jamais devant le texte.
- **Accueil** : titre « Undervolt Review » en Michroma, blanc avec halo cyan puis bleu, qui bourdonne légèrement. Dessous, l'horizon blanc lumineux et une grille cyan en perspective qui défile vers l'avant. Deux traînées de lumière traversent la grille. Le chat pixel art, en contour cyan, est assis sur l'horizon.
- **Fiches de jeu** : panneaux à coins coupés (45°), contour fin `line-idle` qui devient cyan lumineux au survol ou au focus. Jaquette ScreenScraper en grand.
- **Note** : un **disque lumineux** (anneau cyan rempli selon la note sur 10) avec le chiffre au centre.
- **Review à la une** : grand panneau à coins coupés, bouton cyan plein aux coins coupés.
- **Filtres** : onglets texte, l'actif souligné et lumineux.
- **Étiquettes** : plateforme, date, libellés de statistiques, pied de page : en `label` (monospace, majuscules, couleur `muted`).
- **Néon** : le cyan brille fort (halo `glow` en trois couches : proche, moyen, lointain bleu) sur le titre, l'onglet actif, le disque de note et le contour de focus.

## Typo
Michroma (large, technique) pour le titre, les titres de section et les noms de jeux. Barlow pour le texte. Share Tech Mono pour les étiquettes et métadonnées courtes, toujours en majuscules. Jamais Michroma ni Share Tech Mono pour un paragraphe.

## Lisibilité
- Texte courant blanc ou `text-soft`, jamais en cyan sur plus d'une ligne. Contraste WCAG AA partout.
- Titre fluide (`clamp`), panneaux en une colonne sur mobile.
- Les pistes de circuit restent assez sombres pour ne pas gêner la lecture du texte posé dessus.
- `prefers-reduced-motion` : grille fixe, pas de traînées, pas de bourdonnement.

## Interdits
- Pas de couleurs chaudes (orange, rose, rouge), pas de retrowave (soleil, montagnes, chrome).
- Pas de clichés d'arcade (Insert coin, Press start, high scores), pas de police pixel pour le texte. La touche rétro se limite à la police monospace des étiquettes.
- Pas de deuxième couleur néon : pas de vert PCB, de violet ou de magenta.
- Pas de coins arrondis (sauf le disque de note), pas d'ombres grises, pas de glassmorphism.
- Pas de logo, de police ou d'élément graphique repris d'un film ou d'un jeu existant : on reprend l'esthétique, pas la marque. Pas d'Orbitron, d'Inter ni d'emojis comme icônes.
- Le cyan reste sur les lignes, les contours, les notes et les actions : jamais sur les paragraphes.
