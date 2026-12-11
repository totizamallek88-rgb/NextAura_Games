# NextAura Games

Game packages and catalogue metadata for NovOS.

## Layout

```
catalogue/games.json      catalogue the OS reads (id, title, price, exec, accent)
games/<id>/               one directory per title
  game.nta                signed .NTA package
  cover.png               600x900 cover art
  hero.png                1920x1080 hero art
  meta.json               title, version, price, description
```

## Catalogue entry

`catalogue/games.json` is the file NovOS installs to
`/usr/share/novos/data/games.json`. Every field except `id` and `title` is optional.

```json
{
  "games": [
    {
      "id": "nta-aurora-drift",
      "title": "Aurora Drift",
      "cover": "covers/aurora.png",
      "hero": "heroes/aurora.png",
      "exec": "/usr/bin/ntarun /opt/nextaura/games/nta-aurora-drift/game.nta",
      "price": "$24.99",
      "playtimeMins": 0,
      "installed": false,
      "favorite": false,
      "accentR": 20,
      "accentG": 200,
      "accentB": 220
    }
  ]
}
```

`installed: false` puts a title in the Store. `installed: true` puts it on the hub rail
and in the Collection. `exec` is the absolute command the shell runs; it must not rely
on `PATH`, because the shell runs with an empty environment.

## Rules

- No placeholder or test titles in `catalogue/games.json`. An empty `"games": []` is valid
  and renders an empty store.
- `exec` must be an absolute path.
- Packages are signed with the release key; `nta-verify` must pass before a title ships.
