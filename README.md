# watchsize

Compare wristwatches at true size. watchsize reads the specs, prices and product photos of about
5,000 watches from eleven brands' own websites into Postgres, measures each photo's scale, and
lets you put any two watches next to each other at real size.

![Rolex Submariner (41 mm) and Tudor Black Bay 58 (39 mm) at true scale, split along the symmetry axis](docs/screenshots/compare-split.jpg)

| Side by side | Outline |
|---|---|
| ![Patek Philippe Nautilus 5811/1G and Rolex Datejust 41 side by side at true scale](docs/screenshots/compare-side-by-side.jpg) | ![Patek Philippe Aquanaut 5167A photo with the Rolex Explorer 40 traced over it](docs/screenshots/compare-outline.jpg) |

<sub>Product photos © Rolex, Tudor and Patek Philippe, from their websites; shown at reduced size to illustrate the comparison. The images the app downloads are for personal use only.</sub>

## Comparing watches

```sh
watchsize compare        # opens http://127.0.0.1:8765 (this machine only)
```

* **Find watches**: search by brand, model, reference, dial or strap; filter by brand, type (dive,
  chronograph, GMT, pilot, dress) and case size.
* **Pick two** and compare them in three views:
  * **Split**: the left half of one watch joined to the right half of the other, so it reads as
    one watch that changes size in the middle.
  * **Side by side**: both at the same scale, case centres on one line, over a 5 mm grid.
  * **Outline**: one watch as the photo, the other traced over it, showing where its case, lugs
    and bracelet would end.
* Each watch shows its size, thickness, US list price and a link to its page on the brand's site.
* A 50 mm ruler bar lets you set the screen to **life size**. Everything is in the URL, so any
  comparison can be bookmarked or shared.

## What's captured

| Brand | Case size | Thickness | Lug-to-lug | Lug width | US price | Strap & clasp |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| Rolex | ✓ | – | – | – | ✓ | ✓ |
| Tudor | ✓ | ✓ | – | ✓ | ✓ | ✓ |
| Omega | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Longines | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Breitling | ✓ | ✓ | – | ✓ | ✓ | ✓ |
| IWC | ✓ | ✓ | – | ✓ | ✓ | ✓ |
| Grand Seiko | ✓ | ✓ | ✓ | ✓ | – | some |
| Jaeger-LeCoultre | ✓ | ✓ | – | ✓ | ✓ | ✓ |
| Cartier | ✓ | ✓ | – | – | – | ✓ |
| Vacheron Constantin | ✓ | ✓ | – | – | – | ✓ |
| Patek Philippe | ✓ | ✓ | – | – | ✓ | ✓ |

Most brands also give movement details and water resistance, and every watch has a front-shot
photo. "–" means the brand doesn't publish it; fill in what you know with `watchsize set 124060 thickness_mm 12.5`.
Rectangular cases (Reverso, Santos, Tank) get width × length instead of a diameter. Men's and
women's models are both kept, with men's as a label.

## Setup

Needs Python 3.9+ and PostgreSQL.

```sh
git clone https://github.com/clausherther/watchsize.git && cd watchsize
python -m pip install -e .
# set the database in watchsize.toml ([database] url), then:
watchsize init           # creates the watchsize schema
watchsize update         # reads every brand's watches (the first full run can take a few days)
watchsize images         # downloads and measures the front shots
watchsize compare
```

## Keeping it up to date

```sh
watchsize update         # new and changed watches; ends with a table per brand and a list of new models
watchsize images         # front shots for the new ones
watchsize new            # the models the last update found (--days 30 to look further back)
```

`update` continues where it stopped, so run it again if a brand hits the daily request cap.
If a brand's site changes, the summary table flags it in the Audit column. `launchd/` has a job
that runs `update` weekly on a Mac.

The requests are paced (one at a time per site, a few seconds apart, a daily cap) and identify as
`watchsize/0.2 (personal research project)`. A site that blocks automated requests is skipped,
never worked around; Blancpain and TAG Heuer are left out for that reason.

## More

[docs/details.md](docs/details.md) has the full reference: the data model and views, every command,
how each brand is read, how the photos are measured, the discovery audit, and the tests.
