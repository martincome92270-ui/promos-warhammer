# Promos Warhammer

Robot du serveur Discord « Club jeux de société ».

Quatre fois par jour, il lit les dernières nouveautés Games Workshop en promo chez
**Rebel Forge** et **Clic29 Hobby**, puis publie un flux RSS avec image, prix et lien :

- Flux RSS (à donner à DraftBot) : `feed.xml` sur la page GitHub Pages du dépôt
- Aperçu lisible : la page GitHub Pages du dépôt

Lancer à la main : onglet **Actions** → **Promos Warhammer** → **Run workflow**.

Pour exclure un type de produit, ajouter un mot à `BLACKLIST` dans `scraper.py`.
