---
version: alpha
name: Undervolt Review
description: Site perso de reviews de jeux vidéo. Esthétique « architecture hardware » - le site vu comme une carte mère (pistes de circuit, puces, CPU, GPU) tracée en lignes de lumière néon à la Tron (sans en reprendre la marque), avec une légère touche rétro de terminal. Noir profond, un seul néon cyan très lumineux, coins coupés.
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
  cyan: "#4DF3FF"          # le seul néon : contours actifs, impulsions, liens, bouton, notes
  blue: "#1E90FF"          # halo lointain autour du cyan
  ice: "#8FB7FF"           # points faibles
  steel: "#4F76A3"         # note sous-voltée (0 à 2) : acier gris, éteint ; 4,3:1 sur panel, 3,2:1 sur line-dim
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
  near: "0 0 4px cyan 100%"
  mid: "0 0 16px cyan 75%"
  far: "0 0 48px blue 65%"
  aura: "0 0 120px cyan 30%"   # grand halo diffus : titre et puce uniquement
charge:                     # tension d'une note : disque, jauges de critères, canaux de l'histogramme
  color: "{colors.steel} jusqu'à 2, vers {colors.blue} à 6, vers {colors.cyan} dès 8,5 (mélange oklab)"
  core: "filet {colors.text} au cœur des segments allumés (2 px sur le disque), de 0 à 100 % d'opacité entre 8,5 et 10"
  strength: "g = (note − 3) / 7, borné à 0..1 : couches proche et moyenne en g, lointaine en g², éclat (bloom) en hot = (note − 8,5) / 1,5"
  halo-disc-10: "near 4px cyan 100 %, mid 18px cyan 85 %, bloom 32px cyan 60 %, far 52px blue 85 %"
  halo-gauge-10: "near 3px cyan 95 %, mid 14px cyan 75 %, bloom 20px cyan 50 %, far 32px blue 70 %"
  digits: "{colors.text}, jamais de halo ni d'arc ; 7:1 au moins (calcul) contre le halo qui déborde dans le disque à 10"
  photos: "jaquettes et captures passent au-dessus des halos et des arcs (z-index), jamais dessous"
arcs:                       # aura électrique : arcs en lignes brisées qui sortent de la partie allumée
  art: "segments droits brisés, sans courbe ; trois traits par arc : blue 4 px à 35 %, cyan 2 px à 85 %, cœur text 0,8 px (unités de l'image)"
  disc: "2 calques, chacun un bouquet de 2 arcs sur 60° tout au plus du bord extérieur de l'anneau, jusqu'à +16 % du diamètre ; jamais vers l'intérieur ; aucun arc sous 1,7 (l'anneau allumé, 36° par point, est plus court qu'un bouquet)"
  gauge: "1 calque : 3 tuiles (56 × 28 px) de 2 arcs, au-dessus et au-dessous des segments, sur la partie allumée seulement ; sous 56 px allumés, les tuiles se resserrent à la largeur allumée au lieu d'être coupées"
  channel: "1 calque : 2 arcs de 40 px de haut qui sortent des flancs de la colonne allumée, jusqu'à mi-chemin de la colonne voisine au plus, 10 px au maximum (2 px sur un canal étroit, où les colonnes sont à 4 px l'une de l'autre)"
  density: "n = (note − 1) / 9 × 1,05, au moins 0,06 : part des 16 images du cycle qui s'allument (1/16 jusqu'à 1, 2/16 à 3, 6/16 à 5, 10/16 à 7, 15/16 à 9, 16/16 à 10)"
  strength: "opacité 0,55 + 0,065 × note, plafonnée à 1 ; aucun arc à 0 (rien d'allumé)"
motion:
  ignition:                 # allumage façon tube néon, une seule fois au chargement
    duration: 1.2s
    easing: steps
  breathe:                  # respiration lente du halo diffus du titre de la puce
    duration: 2.4s
    delay: 1.2s
    easing: ease-in-out
    range: "opacité du halo 75 à 100 %, moins de 2 inversions par seconde"
  header-pulse:             # impulsion le long de la bordure de l'en-tête
    duration: 600ms
    easing: cubic-bezier(0.7, 0, 0.3, 1)
  hum:                      # bourdonnement, après l'allumage
    duration: 6s
    delay: 1.2s
    easing: linear
  pulse:                    # impulsions de courant, après l'allumage
    duration: 3.8s
    delay: 1.2s
    easing: cubic-bezier(0.7, 0, 0.3, 1)
  charge:                   # jauges de critères de la page d'un jeu, liée au défilement (pas au temps)
    timeline: "view() du critère, de entry 10 % à entry 100 %"
    easing: linear
    range: "segments de 0 à la note, front blanc au bout de la charge, halo qui monte avec elle"
  histogram-charge:         # colonnes de la répartition des notes (/stats/), liée au défilement
    timeline: "view() de l'histogramme, de entry 10 % à entry 100 %"
    easing: linear
    range: "segments de 0 à leur hauteur, halo qui monte avec eux ; pas de front blanc"
  arcs:                     # crépitement des arcs d'une note : 16 images par cycle, sautées sans transition
    duration: "2,4 s − 0,08 s × note : 6,7 images/s (0) à 10 images/s (10)"
    easing: steps
    frames: "chaque image : une autre forme (rotation dans la partie allumée et miroir sur le disque ; miroirs sur les jauges et les canaux, plus un étirement de la hauteur des arcs de 0,85 à 1,15 sur les jauges) ; elle ne s'allume que si la densité de la note dépasse son rang"
    phase: "décalée par la note (−0,37 s par point) et par le rang dans sa liste (2n, 3n, 5n) ; le 2e calque du disque à mi-cycle"
    layer: "calques à part, images fixes, animés par transform et opacity seulement"
components:
  panel:
    background: "{colors.panel}"
    border: "{colors.line-idle}"
    border-active: "{colors.cyan}"
    corner-cut: 18px
  score-disc:
    track: "{colors.line-dim}"
    fill: "{charge.color}"        # acier sous-volté, puis bleu, puis cyan ; filet blanc au cœur à 9-10
    segments: 10                  # une graduation par point, écart de 3,6°
    charge: "{charge}"            # règle la couleur des segments, la force du halo et les arcs
    rounded: "{rounded.disc}"
  criterion-gauge:
    fill: "{charge.color}"        # même charge que score-disc
    gap-paint: "{colors.panel}, {colors.bg} sur la page d'un jeu"  # écarts peints aux couleurs du fond, pour que le halo se pose sur les segments sans masque
    track: "{colors.line-idle}"   # segments vides : un trait de 2 px, la piste non alimentée
    segments: 10                  # un segment rectangulaire par point
    segment-gap: 3px
    height: 10px
    charge: "note / 10"
    rounded: "{rounded.none}"
    review-row-height: 12px       # page d'un jeu : un critère par ligne de review, en grand
  review-link:                    # piste qui branche un critère sur la capture voisine (page d'un jeu)
    color: "{colors.line-idle}"
    width: 1px
    pad: 7px                      # pastille carrée contre le cadre de la capture
  game-specs:                     # métadonnées dans l'en-tête d'un jeu, sérigraphiées comme sur une puce
    name: "{typography.label}"    # 12,4 px, text-soft (11:1 au pire sur l'en-tête)
    value: "Share Tech Mono 17px, majuscules, {colors.text}"
    marker: "{colors.line-idle}"  # filet gauche de 1 px coiffé d'une pastille carrée de 5 px
  game-hero:                      # l'en-tête d'un jeu : le fanart en fond, bien visible
    fanart: "duotone froid : niveaux de gris, contraste 110 %, luminosité 60 %, teinte cyan"
    band: "clamp(9rem, 30vw, 14rem)"           # bande du haut où le fanart se voit (empilé)
    veil: "{colors.bg} : 5 % en haut, 20 % à mi-bande, 78 % au pied de la bande, 82 % en bas"
    veil-screen: "{colors.bg} de gauche à droite : 40 %, 30 % à 46 %, 12 % dès 64 %"  # avec vidéo, dès 64 rem
    plate: "{colors.bg} à 70 %, derrière la colonne de texte seulement, bords fondus sur 2 rem"  # avec vidéo, dès 64 rem
    worst-case: "fanart blanc pur : fond sous le texte à 78 % de bg au moins ; blanc 13,5:1, text-soft 9:1, cyan 10,3:1"
  game-screen:                    # l'écran vidéo monté sur l'en-tête d'un jeu
    frame: "{colors.line-idle}"   # cadre fixe à coins coupés, jamais allumé
    picture: "pleine luminosité, sans halo"
    button-text: "{colors.cyan}"  # contour et texte, 15:1 sur panel
    button-hover: "{colors.bg} sur {colors.cyan}"  # 15,3:1
    button-min-height: 44px
  criterion-weight:               # coefficient d'un critère, seulement s'il dépasse 1
    font: "{typography.label}"    # Share Tech Mono, un cran plus petit : 12,4 px
    color: "{colors.muted}"       # 5,6:1 sur panel
    border: "{colors.line-idle}"  # filet de 1 px, 3,5:1 sur panel
    rounded: "{rounded.none}"
  lang-switch:                    # sélecteur de langue de l'en-tête, lu comme un cavalier (jumper)
    font: "{typography.label}"    # Share Tech Mono 13,5 px, codes « FR » / « EN »
    housing: "{colors.panel}"     # fond plein : les pistes du fond ne passent pas sous le texte
    border: "{colors.line-idle}"  # 1 px, 3,6:1 sur bg, 3:1 sur trace
    idle-text: "{colors.muted}"   # 5,6:1 sur panel
    pin: "5px, {colors.line-idle} au repos, {colors.cyan} actif ou au survol"
    active: "texte et contour {colors.cyan} (15:1 sur panel), pastille avec glow near"
    hover-text: "{colors.cyan}"   # 15:1 sur panel
    min-height: 45px              # 2,5 rem
    rounded: "{rounded.none}"
  effects-switch:                 # interrupteur « Effets animés » du pied de page, lu comme un cavalier sur 3 broches
    font: "{typography.label}"    # Share Tech Mono 13,5 px
    housing: "{colors.panel}"     # fond plein : les pistes du fond ne passent pas sous le texte
    border: "{colors.line-idle}"  # 1 px, 3,6:1 sur bg ; le même filet sépare la case de l'état
    name: "{colors.muted}"        # 5,6:1 sur panel ; {colors.cyan} au survol (15:1)
    pins: "3 broches carrées de 5 px au pas de 9 px, {colors.line-idle} (3,5:1 sur panel)"
    cap: "filet de 1 px, 20 × 13 px, qui couvre deux broches et les prend à sa couleur"
    on: "capuchon sur les broches 1-2, {colors.cyan} (15:1 sur panel) avec glow near ; mot « activés » {colors.cyan}"
    off: "capuchon sur les broches 2-3, {colors.steel} (4,3:1 sur panel), sans halo ; mot « en pause » {colors.muted} (5,6:1)"
    min-height: 45px              # 2,5 rem
    rounded: "{rounded.none}"
  button-primary:
    background: "{colors.cyan}"
    color: "{colors.bg}"
    corner-cut: 12px
  stats-readout:                  # modules de mesure en tête de /stats/
    count-window: "{colors.bg}, filet {colors.line-dim} de 1 px"  # fenêtre d'affichage du compteur
    count: "Michroma clamp(2.5rem, 3vw + 1.5rem, 3.75rem), {colors.text}, calé à droite"  # 20:1 sur bg
    extreme-cover: "clamp(5rem, 16vw, 6.5rem) de large, ratio 3:4, contenue sur {colors.slot}"
  stats-histogram:                # répartition des notes : 11 canaux de segments verticaux
    track: "clamp(8rem, 30vw, 13rem)"  # hauteur des colonnes
    segments: 10                  # un segment = 10 % du canal le plus chargé, 3 px d'écart
    fill: "{charge.color} selon la note du canal (comme score-disc), filet blanc vertical à 9-10"
    unlit: "trait vertical {colors.line-idle} de 2 px"  # 3,5:1 sur panel
    baseline: "{colors.line-idle} 1 px, pastille carrée de 5 px au pied de chaque canal"
    count: "Share Tech Mono, {colors.text} (19,7:1 sur panel), {colors.muted} si vide (5,6:1)"
    score: "{typography.label}, {colors.text-soft} (13,1:1), {colors.muted} si vide"
    max-column: 3rem
  stats-platforms:                # vraie table, lue comme une rangée de jauges
    name: "Share Tech Mono 15,75px, majuscules, {colors.text}"
    rule: "{colors.line-dim} entre les lignes, {colors.line-idle} sous l'en-tête"
    count: "{typography.label}, {colors.text-soft}, calé à droite"
  genre-card:                     # /genres/
    layout: "pictogramme à gauche, nom, compteur et jauge à droite"
    name: "Michroma 1rem, {colors.text}, cyan au survol"
    gauge-height: 8px
  genre-icon:                     # un pictogramme par genre, posé sur une empreinte de puce
    size: 4.5rem                  # viewBox 64, zone du dessin 20 à 44
    package: "carré de 40 unités, coin de la broche 1 coupé, fond {colors.slot}, filet {colors.line-idle} 1,5 px"
    pins: "3 broches de 6 unités par côté, {colors.line-idle} 1,5 px"
    glyph: "trait 2 px (non-scaling), extrémités et angles carrés, sans remplissage ; cyan mêlé à 30 % de line-idle au repos (#3ECBDC, 9,5:1 sur slot)"
    glyph-fill: "{colors.cyan} à 20 % d'opacité, une seule petite surface au plus"
    lit: "survol ou focus de la fiche : dessin {colors.cyan} (13,8:1 sur slot), boîtier et broches cyan, glow near + mid"
  genre-untested:                 # /genres/<slug>/ : jeux pas encore testés
    corner-cut: 12px
    cover: "3,5rem de large, ratio 3:4, contenue sur {colors.slot}"
    title: "Michroma 0,8125rem, {colors.text}, cyan au survol"
---

## Ambiance
Le site est une carte mère vue de dessus, dans le noir. Les panneaux sont des composants (puces, slots), le fond est parcouru de pistes de circuit, et la seule lumière est un néon cyan intense qui trace les contours, comme si le courant passait dedans. Touche rétro légère : les étiquettes et métadonnées sont écrites en police monospace, comme la sérigraphie d'un PCB ou un vieux terminal. Couleurs froides uniquement, un seul néon.

## Où va chaque chose
- **Fond de page** : pistes de circuit imprimé très discrètes (couleur `trace`) : segments droits et coudes à 45°, pastilles carrées aux extrémités. Elles ne s'animent pas et ne passent jamais devant le texte.
- **Accueil : la puce** : un processeur vu de dessus, au centre. C'est un grand panneau dont le coin coupé en haut à gauche est le repère de la broche 1. Des broches (courts traits cyan) bordent ses quatre côtés. Le titre « Undervolt Review » est gravé sur son capot, en Michroma, blanc avec halo cyan puis bleu. Au chargement, la puce s'allume comme un vrai tube néon (`ignition`) : verre presque éteint, deux ratés à demi-intensité, puis pleine lumière. Ensuite le titre bourdonne (`hum`) : de légères variations, et toutes les 6 s un bref double raté. Des pistes `line-idle` partent des broches vers les bords de la page, avec des coudes à 45°. Deux impulsions de courant (`pulse`) courent le long de deux pistes jusqu'à la puce, une fois celle-ci allumée ; elles partent d'une pastille au bord de leur piste. Sur mobile, la puce prend toute la largeur, garde ses broches en haut et en bas, et les pistes latérales disparaissent. Le capot est sérigraphié comme un vrai processeur : le logo gravé à gauche du titre, titre et accroche alignés à gauche à côté de lui (sur mobile, tout est centré, le logo au-dessus) ; une référence `UVR-10` en `label` dans le coin haut droit, et les statistiques en `label` sur la ligne du bas, à l'intérieur du dissipateur.
- **Statistiques sur la puce** (accueil) : deux marquages sérigraphiés en bas du capot de la puce, le nombre de reviews à gauche, la note moyenne à droite. Pas de gros chiffres sur la puce (les grands affichages sont réservés au banc de mesure).
- **Titres de section** : branchés sur un bus. Une piste `line-idle` part du bord gauche de la page et finit sur une pastille carrée cyan allumée (halo `glow` proche et moyen), juste avant le titre : le point de connexion.
- **Une review n'a pas de texte** : c'est une note par critère (entier de 0 à 10, ou « Non applicable ») et une note globale, leur moyenne pondérée à une décimale (« 7,4 » ; une valeur entière s'affiche sans décimale, « 9 »). Aucun extrait nulle part : ni sur les fiches, ni sur la review à la une (qui montre ses 3 meilleurs critères à la place).
- **Fiches de jeu** : panneaux à coins coupés (45°), contour fin `line-idle` qui devient cyan lumineux au survol ou au focus. Jaquette ScreenScraper en grand, puis titre, étiquettes et jauge ; rien en dessous.
- **Jaquettes en pleine couleur** : les jaquettes (fiches, review à la une) sont toujours à pleine luminosité, au repos comme au survol : on ne les assombrit jamais. Le retour au survol ou au focus est porté par le panneau seul (contour qui passe au cyan et halo du `.glow-frame`), jamais par l'image : ni halo, ni éclaircissement, ni filtre sur la photo.
- **Note = tension** : une **jauge** ronde de 10 segments, un par point, remplis selon la note, avec le chiffre blanc au centre. Une note décimale allume une part du segment suivant (7,4 : sept segments pleins, le huitième aux quatre dixièmes) ; le chiffre, à une décimale, tient dans le disque normal comme dans le grand. La note règle aussi la tension, et l'écart doit se lire d'un coup d'œil, toujours dans les bleus froids (même échelle `charge` pour le disque, les jauges de critères et les canaux de l'histogramme) :
  - **Couleur** : 0 à 2, acier gris `steel`, éteint ; puis vers le bleu vif `blue` à 6 ; puis vers le cyan, plein dès 8,5 ; de 8,5 à 10, un **filet blanc** (`text`) s'allume au cœur des segments, comme le cœur chauffé à blanc d'un tube néon en surtension. Jamais de vert, de violet ni de blanc pur sur tout le segment.
  - **Halo** : aucun sous 3 (une note basse est sous-voltée et grise), net dès 6 (couches proche et moyenne qui montent avec la charge), puissant à 8, et à 9-10 un **bloom** cyan large en plus de la couche lointaine bleue.
  - **Aura électrique** (`arcs`) : des **arcs** sortent de la partie allumée et y retombent, comme des décharges entre électrodes ou un anneau de plasma, dessinés au trait comme le reste du site : segments droits brisés, cœur presque blanc dans une gaine cyan puis bleue, quelques branches, jamais de courbe, rien de dessiné « bande dessinée », rien de repris d'un jeu ou d'un film. Sur le disque, deux bouquets d'arcs jaillissent du bord extérieur de l'anneau, jamais vers le chiffre ; sur une jauge, six arcs au-dessus et au-dessous des segments ; sur une colonne de l'histogramme, deux arcs qui sortent de ses flancs. Toujours dans la partie allumée, et ils suivent la charge au défilement. Les arcs **crépitent** : 16 formes par cycle, de 6,7 à 10 images par seconde, sautées sans transition (rotation et miroir sur l'anneau, miroirs et étirement sur les jauges), et chaque image ne s'allume que si la note est assez chargée. La note règle tout, et l'écart se lit d'un coup d'œil :
    - **0 à 3** : sous-volté, un arc faible (55 à 75 %) de temps en temps, une ou deux fois par cycle de 2,4 s ; bien visible quand il part, puis plus rien. Sur le disque, seulement dès 1,7 : en dessous, l'anneau allumé est trop court pour porter un bouquet sans en sortir.
    - **5 à 7** : des arcs réguliers, 6 à 10 images sur 16.
    - **9 à 10** : un crépitement dense, presque continu (15 à 16 images sur 16), à pleine intensité, sur un anneau en surtension (filet blanc, bloom fort) : le disque a l'air sous tension.
    - Ce sont des lignes fines qui changent de forme, jamais un clignotement de tout l'élément ; le chiffre et les segments ne clignotent jamais.
  - Le chiffre reste toujours blanc et lisible, sans halo : seul l'anneau rayonne. La lumière ajoute l'information, elle ne la porte pas seule. Aucun halo ni arc ne touche une photo : les jaquettes, captures et vignettes (`.image-slot`, que portent aussi les jaquettes du banc de mesure et des pages de genre, et `.game-still`) sont posées au-dessus (`z-index`), le halo s'arrête à leur cadre.
- **Jauges de critères** (`.criteria`, page d'un jeu, un critère par ligne de review ; aussi les 3 meilleurs sur la review à la une) : une ligne par critère, séparées par un filet `line-dim` (sur la page d'un jeu, chaque critère a sa propre ligne de review, en grand : voir « Page d'un jeu »). Chaque ligne : le nom en `label`, une jauge horizontale de 10 segments rectangulaires (10 px de haut, 3 px d'écart, aucun arrondi), puis le chiffre blanc en Michroma, comme dans le disque, sans halo. Même charge que le disque : `--score` (0 à 10 ; une moyenne décimale, sur le banc de mesure, allume une part du segment suivant comme sur le disque) remplit les segments, avec la même échelle de couleur, de halo et d'arcs (voir « Note = tension ») : acier sans halo pour une note basse, cyan avec filet blanc et halo fort à 9-10. Les segments vides ne sont qu'un trait `line-idle` de 2 px au milieu, la piste non alimentée : plein et vide se distinguent par la forme, pas seulement par la couleur. Un critère non applicable n'a pas de jauge : « Non applicable » en Barlow `muted` à la place, pour ne jamais le confondre avec un 0. Sur la review à la une, le nom passe au-dessus de la jauge quand la liste est étroite (mobile, et colonne de droite en `md`), à côté dès que la liste fait 26 rem (requête de conteneur), et la jauge reste à 22 rem de large au plus ; sur la page d'un jeu, le nom est toujours au-dessus et la jauge va jusqu'à 34 rem (voir « Page d'un jeu »). Aucune autre animation que les arcs de la note et la charge au défilement de la page d'un jeu.
  - **Coefficient** (`.criterion-weight`) : la note globale est la moyenne **pondérée** des critères notés (chaque critère a un coefficient réglable dans l'admin ; au départ Jouabilité ×3, Tenue dans le temps ×2, les autres ×1). Un critère de coefficient supérieur à 1 porte, après son nom, un petit marquage « ×N » en Share Tech Mono, un cran plus petit que le nom, couleur `muted` (5,6:1 sur `panel`), dans un filet `line-idle` de 1 px sans arrondi : la valeur sérigraphiée à côté d'un composant. Il reste en retrait du nom : jamais de cyan (il n'est pas sous tension), jamais de halo, aucune animation. Coefficient 1 : rien. Le marquage est masqué aux lecteurs d'écran, qui lisent à la place « , coefficient N ». Si le nom et le marquage ne tiennent pas dans la colonne de 9,5 rem, le marquage passe en bloc à la ligne suivante, jamais coupé.
- **Sur le banc d'essai** (review à la une) : la review la plus récente, dans un grand panneau à coins coupés : jaquette à gauche, titre, étiquettes et grand disque à droite, puis ses **3 meilleurs critères** (le plus haut en premier) en jauges de critères, le tout posé en bas comme une plaque, au pied de la jaquette (une colonne sur mobile). Les critères remplacent l'ancien extrait : pas de texte. Ici la liste (`.featured-criteria`) n'a pas son propre cadre, le bloc est déjà un panneau : aucune marge latérale, alignée sur la colonne du titre ; un filet `line-dim` la sépare du titre et des étiquettes, puis un entre chaque critère, et la dernière ligne n'a pas de marge basse, pour que la dernière jauge tombe au pied de la jaquette. Toujours notés (jamais « Non applicable » ici). Bouton cyan plein aux coins coupés quand la page de review existera.
- **Filtres** : onglets texte, l'actif souligné et lumineux.
- **Formulaire de tri et de filtre** (`.filter-form`) : dans un panneau, champs carrés (aucun arrondi) sur fond `bg`, contour `line-idle` (3,5:1 sur `panel`) qui passe au cyan au survol et au focus (plus l'anneau de focus lumineux global), texte `text` en Barlow, étiquettes en `label`, liste déroulante native sombre (`color-scheme: dark`) avec un chevron cyan carré. Une colonne sur mobile, deux dès `sm`, quatre champs et le bouton sur une ligne dès `lg`. Les lignes d'erreur portent un filet `line-idle` à gauche, sans couleur chaude. Le résultat vide est un panneau.
- **Banc de mesure** (`/stats/`, gabarits `templates/stats/index.html` et `_extreme.html`) : la page des statistiques est un banc d'instruments, pas un tableur ni un graphique de bureau. Aucun script, aucune bibliothèque de graphiques : tout est en HTML et CSS, lisible sans CSS. L'onglet « Stats » de l'en-tête est actif sur tout `/stats/` (l'ancienne adresse `/stats/plateformes/` y redirige).
  - **Modules de mesure** (`.stats-readouts`, `.stats-readout`) : une rangée de panneaux. Le nombre de reviews (`.stats-readout-value`) s'affiche dans une **fenêtre d'affichage** : un rectangle `bg` dans un filet `line-dim`, le nombre en grand Michroma blanc (`clamp`, 20:1 sur `bg`), calé à droite comme sur un appareil de mesure, sans halo ni segments imités. La note moyenne est le grand disque, calé à droite lui aussi. Puis la meilleure et la plus basse note (`.stats-extreme`, panneaux cliquables dans un `.glow-frame`) : étiquette, jaquette contenue à gauche (`.stats-extreme-cover`), titre (`.title-link`), plateforme et petit disque posé au pied de la jaquette ; la note basse se distingue d'elle-même, son disque est sous-volté. Une colonne sur mobile, deux dès 40 rem (compteur et moyenne, puis les deux extrêmes), quatre dès 80 rem (les deux modules étroits, les deux extrêmes larges) ; un extrême seul prend la place des deux.
  - **Moyenne par critère** (`.stats-criteria`) : les jauges de critères dans un cadre fixe, avec la moyenne décimale ; deux colonnes de jauges dès 56 rem, la jauge prend toute sa colonne. « Jamais noté » remplace la jauge comme « Non applicable ».
  - **Répartition des notes** (`.stats-histogram`, l'élément marquant de la page) : 11 canaux verticaux, un par point de 0 à 10, comme un afficheur à barres de segments. Chaque canal est une colonne de 10 segments rectangulaires (3 px d'écart, 3 rem de large au plus) qui s'allument de bas en haut selon `--share` (part du canal le plus chargé, de 0 à 100 ; une part entre deux segments allume une part du suivant). La note du canal (`--score` sur `.stats-histogram-fill`) règle sa tension comme sur les jauges (échelle `charge`) : le canal 10 est cyan avec son filet blanc vertical, son halo fort et des arcs qui crépitent sans arrêt sur ses flancs ; le canal 2 est acier gris, sans halo, avec un arc de temps en temps. Un canal vide n'a ni halo ni arc. Au-dessus de la partie allumée, la piste non alimentée : un trait `line-idle` vertical de 2 px. Tous les canaux sont posés sur une même **piste de base** `line-idle` de 1 px qui traverse le panneau, avec une pastille carrée de 5 px au pied de chaque canal (couleur de sa charge, `line-idle` si vide), et le numéro de la note sérigraphié dessous en `label` (`text-soft`, `muted` si vide). Le nombre de reviews est écrit au-dessus de chaque canal en Share Tech Mono (`text`, `muted` pour 0). Un canal non vide allume toujours au moins un demi-segment. À 360 px, les 11 colonnes tiennent sur une ligne (canaux d'environ 22 px). Les canaux **se chargent** au défilement quand l'histogramme entre à l'écran (`histogram-charge`, `animation-timeline: view()`), jamais au temps ; sans `animation-timeline` et sous `prefers-reduced-motion`, ils sont fixes à leur hauteur. Le texte pour lecteurs d'écran (« 2 reviews notées 7 ») porte l'information, la colonne est masquée.
  - **Note moyenne par plateforme** (`.stats-platforms`) : une vraie table (en-têtes de colonne et de ligne, légende masquée), mais lue comme une rangée de jauges : aucun quadrillage, aucune colonne de fond. En-têtes en `label` sur un filet `line-idle` ; une ligne par plateforme, la meilleure en premier, séparées par un filet `line-dim` ; le nom en Share Tech Mono majuscules blanc (marquage de composant), puis une jauge de critère qui prend toute la place restante avec la moyenne décimale en Michroma, puis le nombre de reviews en `label` `text-soft`, calé à droite. Sur mobile, la table garde ses trois colonnes : le nom passe à la ligne, la jauge rétrécit.
- **Genres** (`/genres/`, `templates/tags/index.html`) : une fiche cliquable par genre (`.genre-card`, panneau dans un `.glow-frame`), même grille que l'accueil (1, 2, 3 colonnes). Aucune jaquette : chaque genre a **un pictogramme** (`.genre-icon`, gabarit `templates/tags/_genre_icon.html`, SVG en ligne), à gauche de la fiche, comme un composant soudé sur la carte.
  - **Empreinte** : chaque pictogramme est posé sur la même petite puce vue de dessus : un boîtier carré fond `slot`, filet `line-idle` de 1,5 px, coin de la broche 1 coupé en haut à gauche, trois broches courtes `line-idle` sur chaque côté. Le dessin tient dans le capot (zone de 24 unités sur 64), toujours au centre.
  - **Dessin** : lignes néon seulement, trait de 2 px quelle que soit la taille (`vector-effect: non-scaling-stroke`), extrémités et angles carrés (`square`, `miter`), segments droits et coudes à 45° autant que possible, aucun arrondi, aucun cercle, rien de dessiné « mignon » ; pas de remplissage, sauf une petite surface au plus en cyan à 20 % (pointe nord de la boussole) ou au fond `slot` (curseurs). Même poids pour tous : même trait, même zone, ni texte ni chiffre dedans. Aucun emoji, aucun logo ni motif repris d'un jeu, d'une console ou d'une marque.
  - **Choix du pictogramme** : les genres viennent de ScreenScraper (texte libre), le pictogramme se choisit par mot-clé dans le slug, le plus précis d'abord (un slug qui en contient plusieurs prend le premier trouvé ; la liste fait foi dans `modules/tags/templatetags/genre_icons.py`). Le slug est encadré de tirets avant la recherche, et les mots courts y sont ancrés sur un tiret pour ne prendre que des mots entiers : `-tir-` et `-fps-` doivent être des mots entiers, `-race`, `-beat`, `-sport` et `-role` doivent commencer un mot (« sport » ne prend pas « transport », « role » ne prend pas « controle ») ; les autres mots-clés sont cherchés n'importe où. Tir (`shoot`, `-tir-`, `-fps-`) = un viseur à crochets ; course (`course`, `racing`, `-race`, `pilotage`, `driving`) = une route en perspective ; combat (`combat`, `fight`, `-beat`) = deux chevrons face à face ; sport (`-sport`) = un terrain ; jeu de rôle (`rpg`, `-role`) = une épée à 45° ; stratégie (`strateg`) = un fanion sur sa hampe ; réflexion (`reflex`, `puzzle`) = un taquin à une case vide ; simulation (`simul`) = trois curseurs de console ; plateforme (`platef`, `platform`) = des plateformes en quinconce et un personnage carré ; aventure (`venture`) = une aiguille de boussole ; action = un impact (losange et rayons) ; compilation (`compil`) = trois boîtiers empilés. Aucun mot connu : une **puce vierge**, un carré de die et le repère de la broche 1. Ainsi « Action-Aventure » prend la boussole et « Plateforme / Shooter Scrolling » le viseur.
  - **Tension** : au repos le dessin est sous-volté (cyan mêlé à 30 % de `line-idle`, 9,5:1 sur `slot`) et l'empreinte reste `line-idle`, sans halo. Au survol ou au focus de la fiche, la puce est alimentée : dessin cyan plein (13,8:1), boîtier et broches cyan, halo `glow` proche et moyen (c'est un dessin au trait, pas une photo : le halo est permis). Seule la couleur change (150 ms), rien ne bouge ; sous `prefers-reduced-motion`, aucun fondu. Le pictogramme est décoratif (`aria-hidden`) : le nom du genre porte le sens.
  - À droite (`.genre-card-body`) : le nom du genre en Michroma blanc (cyan au survol ou au focus de la fiche), le nombre de jeux en `label`, la note moyenne en `label` `text-soft` (`.genre-card-score`) suivie d'une petite jauge de critère de 8 px (décorative, masquée aux lecteurs d'écran : le texte porte la note) ; « Pas encore testé » en `label`, sans jauge, pour ne jamais lire un 0. Onglet « Genres » actif sur tout `/genres/`.
- **Page d'un genre** (`/genres/<slug>/`, `templates/tags/detail.html`) : lien de retour en `label` cyan souligné, puis les jeux testés en fiches de review (`reviews/_card.html`, même grille que l'accueil), puis « Pas encore testés » (`.genre-untested`) : des tuiles compactes (cases de 18 rem au moins, une colonne sur mobile), chacune un panneau cliquable aux coins coupés de 12 px (`.genre-untested-item`) : petite jaquette contenue (3,5 rem de large, `.genre-untested-cover`), titre en Michroma 0,8125 rem blanc (cyan au survol ou au focus), plateforme en `label`.
- **Page d'un jeu** (`/jeux/<id>/`, `.game-*`, gabarit `templates/reviews/game.html`) : deux blocs, l'en-tête puis la review ; les images sont dans la review, plus de galerie ni de fiche à part.
  - **En-tête** (`.game-hero`, panneau fixe à coins coupés) : le fanart est **le fond de l'en-tête et doit se lire comme tel**, passé au **duotone froid** (niveaux de gris, luminosité 60 %, teinte cyan ; jamais en couleurs, jamais de halo). On n'assombrit que ce qui est derrière le texte, pas tout l'en-tête. Empilé (mobile, et sans vidéo) : en haut, une bande haute (`clamp(9rem, 30vw, 14rem)`) où le fanart est presque nu (voile `bg` de 5 % en haut, 20 % à mi-bande), puis le voile monte à 78 % au pied de la bande, là où commence le texte, et 82 % en bas. Dans `.game-hero-text` : le logo du jeu (`.game-wheel`, 6 rem de haut au plus, sans halo), le titre (Michroma, `clamp`), puis la fiche sérigraphiée. Quand le jeu a une vidéo, l'écran est monté sur la carte à côté du texte dès 64 rem (empilé dessous avant) : plus de bande, et le fanart est **éclairé autour de l'écran** : un voile léger de gauche à droite (40 % au bord gauche, 30 % à 46 %, 12 % dès 64 %), plus une **plaque** `bg` à 70 % derrière la colonne de texte seulement (`.game-hero-text::before`) : collée au bord gauche, elle déborde de 2 rem au-dessus et au-dessous du texte et traverse l'espace jusqu'à l'écran, ses bords fondus sur cette marge (aucun flou, ce n'est pas du verre). Au-dessus et au-dessous du texte, autour et à droite de l'écran, le fanart se voit franchement. Le titre y descend à `clamp(1.5rem, …, 2.25rem)`. Pire cas calculé (fanart blanc pur après duotone, `#6BCCEF`) : le fond sous le texte est toujours à 78 % de `bg` au moins (79 % à 82 % dans la plaque) : titre et valeurs 13,5:1, étiquettes `text-soft` 9:1, liens de genre cyan 10,3:1. Sans fanart, l'en-tête n'est qu'un panneau, sans voile ni plaque.
  - **Fiche sérigraphiée** (`.game-specs`) : les métadonnées (plateforme, date de sortie, développeur, éditeur, joueurs, note de la communauté, genres) se lisent comme les marquages imprimés sur une puce, pas comme un tableau : une grille souple (cases de 9,5 rem au moins), chaque marquage tenu par un filet `line-idle` de 1 px à gauche, coiffé d'une pastille carrée de 5 px (le repère de la broche 1). Nom en `label` `text-soft` 12,4 px, valeur dessous en Share Tech Mono 17 px majuscules, blanche. Les genres prennent toute la ligne, en liens cyan soulignés. Aucune grille de filets, aucun fond.
  - **Écran** (`.game-screen`) : la vidéo tourne en boucle, sans lecteur, dans un cadre fixe (`.panel-still`, contour `line-idle`, jamais allumé). L'image est à **pleine luminosité**, comme les jaquettes et les captures ; aucun halo sur l'image et le cadre reste éteint. Image contenue (jamais rognée), 70 % de la hauteur de la fenêtre au plus, sur fond `bg`. Sous l'image, un bandeau (`.game-screen-controls`, filet `line-dim` au-dessus) porte à droite les deux commandes (`.game-screen-btn`) : contour 1 px et texte cyan en Share Tech Mono majuscules (15:1 sur `panel`), fond cyan et texte `bg` au survol (15,3:1), 44 px de haut au moins, largeur fixée pour que le changement de libellé (« Activer le son » / « Couper le son », « Pause » / « Lecture ») ne fasse pas bouger la ligne, anneau de focus global. Sans JavaScript, le bandeau reste caché et les commandes natives de la vidéo restent. Sous `prefers-reduced-motion`, rien ne démarre seul : l'affiche (le fanart en couleurs) reste jusqu'à « Lecture ».
  - **Review** (`bus-heading` « Notre review ») : d'abord le chapeau, le synopsis (`.game-intro` : « Synopsis » en `label`, texte `text-soft` de 65 caractères au plus, filet `line-idle` à gauche comme la fiche) ; à côté dès qu'il y a la place (`.game-review-lead`), la tête de review (`.game-review-head` : jaquette dans un cadre `.panel-still`, puis le grand disque de note et la date posés au pied de la jaquette ; sinon « Pas encore de review »). Puis les critères en **zig-zag** (`.game-review-rows`) : sur mobile une colonne, chaque critère suivi de sa capture, les critères séparés par un filet `line-dim`. Dès 48 rem, deux colonnes : une capture (`.game-still`, cadre `.panel-still`) occupe une colonne sur la hauteur de deux critères, posés et centrés dans l'autre ; le côté de la capture alterne d'un bloc à l'autre. Chaque critère est **branché sur sa capture** par une piste `line-idle` de 1 px qui part du chiffre et finit sur une pastille carrée de 7 px contre le cadre : la jauge alimente l'image. Les critères qui n'ont plus de capture à côté prennent toute la largeur, sans piste. Ici chaque critère est en grand : nom au-dessus en `label` `text-soft`, jauge de 12 px sur toute la colonne (34 rem au plus), chiffre en Michroma fluide (`clamp`, jusqu'à 30 px). Les captures restantes forment une bande (`.game-stills` : cases de 15 rem au moins, ratio 4:3, image contenue sur fond `slot`), puis le bouton du manuel.
  - **Vie** : les captures et la jaquette sont à pleine luminosité, sans effet au survol (leurs cadres `.panel-still` ne s'allument pas : elles ne sont pas cliquables). Les jauges de critères **se chargent** quand elles entrent à l'écran (`charge`, animation liée au défilement par `animation-timeline: view()`, jamais au temps) : les segments se remplissent de gauche à droite pendant que le critère monte dans la fenêtre, avec un front blanc au bout de la charge et un halo qui grandit avec elle ; une fois le critère entré en entier, la jauge est à sa note et ne bouge plus, sauf ses arcs. Le chiffre est toujours juste, même pendant la charge. Sans `animation-timeline`, et sous `prefers-reduced-motion`, la jauge est fixe, à sa note d'emblée. Aucun éclat : la charge suit le défilement.
  - Aucun halo sur une photo ni sur la vidéo : seuls le titre, la jauge et les commandes au focus rayonnent.
- **Cadre fixe** (`.panel-still`) : un panneau qui n'est pas cliquable (image, écran vidéo, en-tête d'un jeu) ne s'allume pas au survol.
- **Lien de titre** (`.title-link`) : le titre d'une fiche ou de la review à la une reste blanc en Michroma ; au survol il devient cyan et souligné ; le focus garde l'anneau global.
- **Liens étiquette** (`a.label`, genres) : cyan souligné, blanc au survol, pour qu'ils se distinguent des étiquettes simples.
- **Emplacements d'images** (`.image-slot`) : la jaquette (2D ou boîte 3D, ratios variables) est contenue, jamais rognée, sur fond `slot`, posée au-dessus des halos et des arcs des notes.
- **Admin** : les gabarits d'import ScreenScraper gardent le style de l'admin Django ; ni Tailwind ni charte publique.
- **Focus clavier sur un panneau cliquable** (`a.panel`) : le `clip-path` couperait l'anneau global, donc le contour cyan s'épaissit à 3 px vers l'intérieur et le halo vient du `.glow-frame` parent. Le bouton plein passe au blanc au focus, avec le même halo.
- **Liens dans le texte** (`.link`) : cyan souligné, blanc au survol. Titre de page (`.page-title`) : Michroma fluide, `clamp`.
- **Logo** : une puce vue de dessus, broches sur les quatre côtés, coin de la broche 1 coupé, avec un « V » tracé en pistes à l'intérieur. Il est cyan sur fond transparent et porte déjà son propre halo : on ne lui ajoute pas de `glow`. L'original est dans `frontend/brand/logo-source.jpg`. Les versions servies sont dans `static/img/`, détourées : l'opacité vient de la luminosité, pour que le halo se pose sur les pistes du fond sans carré noir. Dans l'en-tête, il est à gauche du nom du site, 40 px de haut ; sur le capot de la puce, 64 px sur mobile et 96 px sur grand écran. Toujours décoratif (`alt=""` : le nom du site, juste à côté, porte le sens). Il sert aussi de favicon.
- **En-tête** : sa bordure basse est une piste. Quand la souris ou le focus clavier entre dans l'en-tête, une impulsion de courant la parcourt de gauche à droite (`header-pulse`, la même que sur les pistes de la scène), puis la piste s'allume en cyan avec son halo `glow` tant qu'on reste dans l'en-tête. Pas de cœur blanc, pas de déploiement, pas de vibration.
- **Sélecteur de langue** (`.lang-switch`, en-tête, après les onglets) : le site existe en français (sans préfixe d'URL) et en anglais (sous `/en/`, chemins traduits) ; le sélecteur mène à la même page dans l'autre langue, par de simples liens. Il se lit comme un **cavalier** (jumper) sur une rangée de broches : deux cases accolées « FR » et « EN » en Share Tech Mono, chacune dans un filet `line-idle` de 1 px sur fond `panel` plein (les pistes du fond ne passent pas sous les lettres), précédée d'une pastille carrée de 5 px, la broche. Au repos : texte `muted` (5,6:1 sur `panel`), broche `line-idle`. La langue active (`aria-current="true"`) porte le cavalier : contour de sa case, texte et broche en cyan (15:1 sur `panel`), la broche seule avec le halo proche ; jamais de fond plein, pour ne pas rivaliser avec le logo ni l'onglet actif. Au survol, une case inactive passe son texte et sa broche au cyan, sans halo ni contour. Aucun arrondi, focus clavier par l'anneau lumineux global, cases de 45 px de haut au moins (cible tactile). Le texte visible est le code ; le nom de la langue est lu par les lecteurs d'écran (et en infobulle). Sur mobile, l'en-tête passe à la ligne (`flex-wrap`) : le sélecteur suit les onglets sur leur ligne s'il tient, sinon il prend la ligne suivante, calé à gauche avec eux, sans jamais réduire l'écart entre les onglets. Seule animation : la couleur au survol (150 ms), coupée sous `prefers-reduced-motion`.
- **Interrupteur d'effets** (`.effects-switch`, pied de page de chaque page, après la devise ; sur mobile, la ligne passe à la ligne et il se cale à gauche sous la devise) : un bouton bascule (`aria-pressed`) qui met en pause les animations d'ambiance de tout le site (voir « Mouvement qui dure » dans Lisibilité). Il se lit comme un **cavalier** (jumper) sur une rangée de trois broches, cousin du sélecteur de langue : boîtier `panel` plein dans un filet `line-idle` de 1 px, 45 px de haut au moins (cible tactile), aucun arrondi.
  - **Cavalier** (`.effects-switch-jumper`, décoratif, `aria-hidden`) : à gauche, trois broches carrées de 5 px `line-idle` au pas de 9 px. Le capuchon, un filet de 1 px de 20 × 13 px, couvre deux broches et les prend à sa couleur. Effets activés : sur les broches 1-2, filet et broches cyan avec le halo proche. En pause : sur les broches 2-3, acier `steel` (4,3:1 sur `panel`), sans halo, la broche 1 laissée nue.
  - **Texte** : le nom fixe « Effets animés » en `label` `muted` (5,6:1), puis l'état dans sa propre case, derrière un filet `line-idle` : « activés » en cyan (15:1), « en pause » en `muted`. La case garde la largeur du mot le plus long, pour que le bouton ne change pas de taille. L'état se lit trois fois : la position du capuchon, le mot, la couleur ; jamais par la couleur seule. Le mot est masqué aux lecteurs d'écran, qui entendent le nom fixe et l'état « enfoncé » ou non du bouton.
  - **Vie** : au survol, le nom passe au cyan ; focus clavier par l'anneau lumineux global. Le changement d'état est instantané : aucune transition, aucun glissement du capuchon, rien d'animé, sous `prefers-reduced-motion` comme ailleurs. Sans JavaScript, le bouton reste caché (`hidden`) : rien ne le ferait marcher.
- **Étiquettes** : plateforme, date, pied de page : en `label` (monospace, majuscules, couleur `muted`), chacune séparée, sans point médian.
- **Néon** : tout ce qui est sous tension brille, fort. Halo `glow` en trois couches (proche, moyen, lointain bleu) sur le titre, l'onglet actif, les impulsions et le contour de focus ; sur le disque et les jauges, le halo suit la note (échelle `charge`), et des arcs électriques en sortent (`arcs`). La puce est alimentée : son contour cyan rayonne en permanence, et le titre gravé dessus porte en plus l'`aura`. Les panneaux et le bouton s'allument au survol ou au focus : contour cyan et halo qui suit les coins coupés. Les pistes restent éteintes (`line-idle`) : seul le courant brille. Après l'allumage, le halo diffus du titre de la puce respire lentement (`breathe`) ; le cœur blanc du texte ne bouge jamais.

## Voix
Humour hardware léger : quelques clins d'œil (banc d'essai, mise sous tension, compteur, volts), mais chaque texte reste clair pour quelqu'un qui ne connaît rien au hardware. Un clin d'œil par bloc au plus, et jamais le même deux fois sur un même écran.
- Accroche : « Des jeux testés à pleine charge, notés sur 10. »
- Sections : « Sur le banc d'essai » (la plus récente), « Déjà testés » (les suivantes).
- Statistiques (marquages de la puce, factuels, sans clin d'œil : l'accroche porte déjà celui de la puce) : « 12 reviews » et « Note moyenne 7,4 sur 10 » ; sans review, rien (le bloc vide le dit déjà).
- Chargement : « Mise sous tension… », le seul moment où la puce porte deux clins d'œil. Vide : « Aucun jeu sur le banc pour l'instant. »
- Pied de page : « Moins de volts, plus d'avis. »
- Les actions gardent des verbes simples qui disent ce qui se passe (« Écrire une review ») ; les erreurs expliquent le problème et la solution, sans blague.
- **Deux langues** : le site existe en français et en anglais. Tout texte d'interface passe par la traduction de Django (`{% translate %}`, `gettext`) : jamais de texte en dur dans une seule langue. L'anglais suit les mêmes règles de ton : clair d'abord, un clin d'œil hardware par bloc au plus, verbes simples, casse de phrase, pas de traduction mot à mot d'un jeu de mots qui ne tient pas en anglais (on en trouve un équivalent, ou on dit les choses simplement). Les codes du sélecteur (« FR », « EN ») ne se traduisent pas.

## Typo
Michroma (large, technique) pour le titre, les titres de section, les noms de jeux et de genres, et les chiffres (notes du disque et des critères, compteur de reviews des stats). Barlow pour le texte. Share Tech Mono pour les étiquettes et métadonnées courtes, toujours en majuscules. Jamais Michroma ni Share Tech Mono pour un paragraphe.
Les trois polices sont servies par le site lui-même (`static/fonts/`, sous-ensemble latin, licence SIL OFL), jamais depuis Google : une visite n'envoie l'adresse de personne ailleurs. Une nouvelle graisse ou police s'ajoute là, avec son `@font-face`.

## Lisibilité
- Texte courant blanc ou `text-soft`, jamais en cyan sur plus d'une ligne. Contraste WCAG AA partout.
- Titre fluide (`clamp`), panneaux en une colonne sur mobile.
- Les pistes de circuit restent assez sombres pour ne pas gêner la lecture du texte posé dessus.
- Scintillement néon : jamais plus de 3 éclats par seconde (WCAG 2.3.1) pour tout ce qui est grand (titre, puce, panneaux), et les ratés ne descendent pas sous 40 % d'intensité après l'allumage initial. Seuls les arcs des notes, petits et fins, crépitent plus vite, dans le budget ci-dessous.
- La puce garde une hauteur minimale, pas fixe : le texte agrandi par l'utilisateur ne doit jamais être coupé.
- La respiration (`breathe`) reste lente (moins de 2 inversions par seconde) et ne touche que le halo diffus, jamais le texte ni une grande surface. Aucun tremblement de position, nulle part, sauf les arcs des notes, qui sautent d'une forme à l'autre.
- **Arcs et éclats (WCAG 2.3.1)** : la limite de 3 éclats par seconde vaut pour les éclats qui dépassent le seuil de surface : ensemble, plus de 25 % d'un champ de 10° (341 × 256 px), soit **21 824 px²**. Les arcs crépitent plus vite (jusqu'à 10 images par seconde, donc jusqu'à 5 paires allumé/éteint par seconde en un point), ce qui n'est permis que parce que leur surface reste loin de ce seuil. Budget, en comptant toute la gaine (largeur 4 unités, cœur et cyan compris) comme une surface qui change :
  - Tout est compté en px CSS au zoom 100 %, avec la racine du site à **18 px** (1 rem = 18 px).
  - une tuile d'arcs de jauge (un arc au-dessus, un au-dessous) : 55 à 80 px de trait × 4 px ≈ **270 px²** ; 3 tuiles par jauge, **≈ 800 px² au plus par jauge** et par image. Les tuiles sont en px : leur surface ne suit pas le zoom du texte ;
  - un disque : 2 calques (≈ 80 et 90 unités de trait × 5 unités ; 1 unité = 1 % du diamètre). Grand disque (6 rem = 108 px, 1,08 px par unité) : **≈ 1 000 px²**, ≈ 1 050 px² dans les images agrandies à 1,04. Petit disque (4 rem = 72 px) : **≈ 440 px²**. Les disques sont en rem : avec le texte agrandi à 200 %, leur surface est multipliée par 4 (≈ 4 200 px² pour le grand disque, 19 %) ;
  - une colonne de l'histogramme : 2 arcs de ~43 px × 4 px ≈ **340 px²** au plus (moins quand les arcs sont resserrés dans un canal étroit) ;
  - pire champ de 341 × 256 px, même si **tout** partait dans la même image :
    - 5 lignes de critères (deux colonnes de jauges dès 56 rem, mais le nom de 9,5 rem les sépare : 4 tuiles au plus par ligne dans 341 px) ≈ 5 × 4 × 270 = **5 400 px², 25 % du seuil** (le pire cas du site) ;
    - la table des plateformes : 5 lignes au plus (≈ 60 px chacune), 3 tuiles par ligne sur mobile ≈ 5 × 800 = **4 000 px², 18 %** (2 tuiles par ligne sur grand écran, ≈ 2 700 px²) ;
    - les 11 canaux de l'histogramme sur un écran étroit ≈ 11 × 340 = **3 700 px², 17 %** ;
    - la review à la une, un grand disque et 3 jauges ≈ 1 050 + 3 × 800 = **≈ 3 500 px², 16 %** (3 700 en comptant large, joints compris) ;
    - les fiches de genre (1 à 3 colonnes) : une jauge de 8 px par fiche, et 2 rangées de fiches au plus dans 256 px de haut ; dans 341 px de large, l'espace entre deux jauges voisines (marges, pictogramme et gouttière, ≈ 190 px) ne laisse passer qu'une jauge par rangée ≈ 2 × 800 = **1 600 px², 7 %** ;
    - sur l'accueil (fiches), un champ ne contient qu'un petit disque.
  - Le seuil n'est jamais atteint, et en pratique les arcs sont désynchronisés (phase par la note, par le rang 2n, 3n, 5n dans sa liste, second calque du disque à mi-cycle) et une note sous 9 n'allume qu'une partie des images : la surface qui change en même temps est bien plus faible.
  - Les arcs sont des lignes fines (cœur de 0,8 à 1,2 unité) ; aucun élément n'allume ni n'éteint toute sa surface ; segments, chiffre et halo ne clignotent pas.
  - Tout nouvel emplacement de note qui mettrait plus de 5 lignes de jauges, 11 canaux ou 2 grands disques dans 341 × 256 px doit refaire ce calcul.
- **Mouvement qui dure (WCAG 2.2.2)** : les arcs des notes et les autres animations d'ambiance (le bourdonnement `hum` du titre, la respiration `breathe` du halo de la puce, les impulsions `pulse` des pistes de la scène) démarrent seuls et durent plus de 5 s. Le critère 2.2.2 demande de pouvoir les mettre en pause, et `prefers-reduced-motion` ne suffit pas. L'interrupteur « Effets animés » (voir « Interrupteur d'effets »), dans le pied de page de chaque page, les met en pause pour tout le site : `static/js/effects.js` pose `data-effects="off"` sur `<html>` et retient le choix (`localStorage`) d'une page et d'une visite à l'autre ; chargé dans `<head>`, il l'applique avant le premier affichage. Sous `:root[data-effects="off"]`, elles s'arrêtent comme sous `prefers-reduced-motion` (arcs figés sur leur première forme, impulsions arrêtées près de la puce, titre et halo fixes). Les charges au défilement (liées au défilement, pas au temps), l'allumage unique (1,2 s) et l'impulsion de l'en-tête (au survol seulement, 600 ms) ne sont pas concernés ; la vidéo d'un jeu a ses propres commandes (« Pause »). Tout nouvel effet qui démarre seul et dure plus de 5 s doit s'ajouter à ce crochet.
- Coût des arcs : chaque calque d'arcs est une image fixe (SVG, sa gaine lumineuse dessinée dedans : aucun `filter`), animée par `transform` et `opacity` seulement, avec `steps()` : le navigateur la compose sans recalculer le style ni repeindre. Elle est à part du calque filtré qui porte le halo, qui n'est jamais refait. Les halos ne bougent plus du tout (plus de frémissement). Seule exception : pendant la charge au défilement, la largeur (ou la hauteur) du calque d'arcs d'une jauge suit `--power`, donc il est repeint à chaque pas de défilement, comme la jauge elle-même.
- `prefers-reduced-motion` : puce allumée d'emblée, impulsions arrêtées près de la puce (visibles), pas de bourdonnement ni de respiration ; la piste de l'en-tête s'allume sans impulsion ; jauges de critères à leur note d'emblée ; colonnes de la répartition des notes à leur hauteur d'emblée ; les arcs ne crépitent pas : ils restent figés sur leur première forme, pour qu'une note haute garde son aura : aucun jusqu'à 4,4 environ, un tiers de leur force à 5, pleine force dès 6,1 environ, avec la couleur, le filet blanc et le halo de leur note ; vidéo d'un jeu arrêtée sur son affiche.

## Interdits
- Pas de couleurs chaudes (orange, rose, rouge), pas de retrowave (soleil, montagnes, chrome).
- Pas de clichés d'arcade (Insert coin, Press start, high scores), pas de police pixel pour le texte. La touche rétro se limite à la police monospace des étiquettes.
- Pas de deuxième couleur néon : pas de vert PCB, de violet ou de magenta.
- Pas de coins arrondis (sauf le disque de note), pas d'ombres grises, pas de glassmorphism.
- Pas de logo, de police ou d'élément graphique repris d'un film ou d'un jeu existant : on reprend l'esthétique, pas la marque. Pas d'Orbitron, d'Inter ni d'emojis comme icônes.
- Pas de halo sur une photo, et aucun filtre qui l'assombrit, l'éclaircit ou la fait briller au survol ; les images en couleurs sont toujours dans un cadre. Jaquettes, captures et vidéo restent en pleine couleur, à pleine luminosité ; seul le fanart de l'en-tête d'un jeu, qui sert de fond et non d'image, passe en duotone cyan.
- Le cyan reste sur les lignes, les contours, les notes et les actions : jamais sur les paragraphes.
