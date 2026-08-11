# Polices

Dépose ici les `.ttf` / `.otf` que tu veux utiliser pour les titres. reelgen
cherche dans l'ordre :

1. les chemins listés dans `config.yaml` (`fonts.bold`, `fonts.regular`) ;
2. `assets/fonts/Inter-Bold.ttf` puis `assets/fonts/Montserrat-Bold.ttf` ;
3. les polices système (DejaVu, Liberation, Arial, Helvetica) ;
4. la police Pillow par défaut, en dernier recours — le rendu est alors moche,
   et `reelgen doctor` le signale.

Les fichiers de ce dossier ne sont pas versionnés : vérifie la licence de
chaque police avant de l'utiliser dans des vidéos publiées.
