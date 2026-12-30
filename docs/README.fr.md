# Toris Asset Doctor

Un outil Rust en ligne de commande, utilisable hors ligne, pour repérer les problèmes courants de taille et de chemin des fichiers PNG avant de publier un jeu ou une application. Il ne modifie pas les images et ne nécessite ni compte, ni clé API, ni envoi de fichiers.

[English](../README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · Français

## 1. Essayer les exemples

Vous avez besoin de [Rust et Cargo](https://rustup.rs/) 1.85 ou ultérieur et d'un éditeur de liens natif fonctionnel. Ouvrez un terminal dans le dossier du code source contenant `Cargo.toml`, puis exécutez :

```sh
cargo run --locked --offline -- scan examples/demo/clean
cargo run --locked --offline -- scan examples/demo/oversized
```

Le premier dossier contient deux PNG valides : code de sortie attendu 0. Le deuxième contient un PNG de 4097 × 8 : avertissement de dimension et code de sortie 1.

## 2. Installer puis analyser ses propres images

```sh
cargo install --path . --locked --offline
toris-asset-doctor --version
toris-asset-doctor scan examples/demo/clean --require-assets
```

Remplacez `"My Game/Assets"` par le chemin de votre dossier. Cette page explique l'installation à partir du code source. Choisissez la commande selon les formats à analyser : par défaut, seuls les PNG sont pris en compte.

Pour analyser uniquement les PNG :

```sh
toris-asset-doctor scan "My Game/Assets" --require-assets
```

Pour analyser les JPEG ou les WebP statiques, ajoutez les options des formats voulus. Cet exemple analyse les trois formats :

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --require-assets
```

Avec `--require-assets`, une analyse terminée renvoie le code **1** si aucune métadonnée des formats sélectionnés n'a pu être lue. Cette option n'exige pas la présence de chaque format sélectionné. Ne l'omettez que si un inventaire vide est intentionnel. Vérifiez le nombre de métadonnées affiché ; ajoutez `--json` à la commande choisie pour obtenir les détails par fichier.

Pour un autre projet, indiquez son chemin absolu réel ou ouvrez un terminal dans ce projet puis analysez `./Assets`. Un chemin racine contenant `..`, un lien symbolique ou un point d'analyse NTFS (reparse point) est refusé.

## 3. Vérifications proposées

Signature et en-tête IHDR du PNG, dimension supérieure à 4096 pixels, taille de fichier supérieure à 8 Mio, chemins relatifs distincts qui ne diffèrent que par la casse des lettres ASCII. Le code de sortie 0 signifie qu'aucun problème n'a été relevé, 1 qu'au moins un problème a été relevé, et 2 que l'analyse est incomplète ou que la commande est invalide.

Les chemins relatifs PNG incompatibles avec les chemins Windows ordinaires (caractères réservés, noms de périphériques, espaces ASCII initiaux ou finaux et points finaux) déclenchent également un avertissement. Les PNG lisibles sous Unix restent dans l’inventaire ; un nom qui ne se terminerait par `.png` qu’après suppression des espaces ou points finaux déclenche un avertissement sans lecture de l’en-tête. Sous Windows, un nom dangereux est ignoré et l’analyse devient incomplète.

Les limites par défaut et maximales sont de 20 000 entrées et une profondeur de 32. Les liens symboliques et points d'analyse NTFS (reparse points) statiques ne sont pas suivis. Le décodage intégral des pixels, le contrôle CRC, la détection d'images en double et la certification pour les boutiques d'applications ne sont pas pris en charge. Utilisez un dossier de confiance qui ne change pas pendant l'analyse.

L’option `--jpeg` ajoute les en-têtes de trame JPEG et leurs dimensions encodées à l’analyse PNG (sans rotation EXIF ni décodage complet). La sortie PNG par défaut reste inchangée ; le JSON de ce mode utilise le schéma 3. Voir le [guide JPEG (en anglais)](JPEG.md). L’option distincte `--webp` permet de vérifier les métadonnées WebP statiques et utilise le schéma JSON 4. Les WebP animés, SVG et autres formats ne sont pas pris en charge. Voir le [guide WebP (en anglais)](WEBP.md).

Voir le [guide en anglais](../README.md) pour les options et détails. [Contribuer](../CONTRIBUTING.md) · [Licence MIT](../LICENSE)
