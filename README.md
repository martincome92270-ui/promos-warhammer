# Promos Warhammer 40K

Robot du serveur Discord « Club jeux de société ».

Deux fois par jour, il lit la catégorie **Warhammer 40K** de **Clic29 Hobby**
(toute la gamme en promo), repère les dernières boîtes ajoutées et publie un flux RSS
avec image, prix, lien et un lien pour comparer chez **Rebel Forge** :

- Flux RSS (à donner à DraftBot) : `feed.xml` sur la page GitHub Pages du dépôt
- Aperçu lisible : la page GitHub Pages du dépôt

Le robot respecte le robots.txt de Clic29 (pas de pages triées, une pause entre les pages).
Rebel Forge, Wayland Games et My Hobby Place bloquent les robots : ils ne sont pas lus.

Lancer à la main : onglet **Actions** → **Promos Warhammer** → **Run workflow**.

Pour exclure un type de produit, ajouter un mot à `BLACKLIST` dans `scraper.py`.
