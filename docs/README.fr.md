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
toris-asset-doctor scan examples/demo/clean
toris-asset-doctor scan "My Game/Assets"
toris-asset-doctor scan "My Game/Assets" --json
```

Remplacez `"My Game/Assets"` par le chemin de votre dossier. Cette page explique l'installation à partir du code source.

Pour un autre projet, indiquez son chemin absolu réel ou ouvrez un terminal dans ce projet puis analysez `./Assets`. Un chemin racine contenant `..`, un lien symbolique ou un point d'analyse NTFS (reparse point) est refusé.

## 3. Vérifications proposées

Signature et en-tête IHDR du PNG, dimension supérieure à 4096 pixels, taille de fichier supérieure à 8 Mio, chemins relatifs distincts qui ne diffèrent que par la casse des lettres ASCII. Le code de sortie 0 signifie qu'aucun problème n'a été relevé, 1 qu'au moins un problème a été relevé, et 2 que l'analyse est incomplète ou que la commande est invalide.

Les limites par défaut et maximales sont de 20 000 entrées et une profondeur de 32. Les liens symboliques et points d'analyse NTFS (reparse points) statiques ne sont pas suivis. Le décodage intégral des pixels, le contrôle CRC, la détection de doublons visuels, les autres formats et la certification pour les boutiques d'applications ne sont pas pris en charge. Utilisez un dossier de confiance qui ne change pas pendant l'analyse.

## Option : repérer les PNG identiques octet par octet

```sh
cargo run --locked --offline -- scan examples/duplicates --duplicates
```

L'analyse normale ne recherche pas les fichiers en double. Les trois PNG de l'exemple font chacun 180 octets et produisent les mêmes pixels après décodage. Deux seulement sont strictement identiques ; le troisième diffère par ses métadonnées textuelles PNG. Le résultat attendu est un groupe de fichiers identiques, avec le code de sortie 1. Cette option ne recherche pas les images visuellement similaires, ne supprime aucun fichier et n'indique pas l'espace disque récupérable.

La lecture cumulée des données des deux côtés des comparaisons est limitée à 64 Mio, et le nombre de comparaisons à 16 384 paires. Si l'analyse est incomplète, les groupes sont vides et le code de sortie est 2. `--duplicates --json` fournit le schéma 2 et le champ `duplicate_scan` ; le JSON ordinaire reste au schéma 1. Consultez le [guide en anglais](../README.md) pour les détails.

Voir le [guide en anglais](../README.md) pour les options et détails. [Contribuer](../CONTRIBUTING.md) · [Licence MIT](../LICENSE)
