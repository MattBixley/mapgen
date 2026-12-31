# Credits

mapgen stands on other people's work. This page names the programs it runs, the libraries it is built from, the data it reads and the published methods it follows. Licences were checked against each project's repository or package metadata on 2026-12-15.

## External programs

mapgen runs these as separate programs. It does not modify them or link to them.

| Program | Authors | Licence | How mapgen uses it |
|---|---|---|---|
| [karttapullautin](https://github.com/karttapullautin/karttapullautin) (`pullauta`) | Original Perl Karttapullautin by Jarkko Ryyppö ([routegadget.net/karttapullautin](https://www.routegadget.net/karttapullautin/)); Rust port by Raphaël Stefanini, with Anton Berneving and the karttapullautin contributors | GPL-3.0 | Contours, cliffs, knolls and vegetation from lidar. `mapgen setup` downloads the official v2.16.1 release binary for your OS from the project's GitHub release, checks its SHA-256 against a value pinned in mapgen, and runs it unmodified. mapgen does not redistribute it. |
| [LAStools](https://github.com/LAStools/LAStools) | rapidlasso GmbH, founded by Martin Isenburg | Open-source tools: LGPL-2.1 (`COPYING.txt` in the repository). The rest of the LAStools suite is commercial. | Only the open-source `las2las` (clip tiles, drop noise classes) and `lasinfo` (point counts). `mapgen setup` downloads the official v2.0.5 release from the project's GitHub, checks its SHA-256 against a value pinned in mapgen, and keeps only those two programs and the licence files, unmodified. mapgen never uses the licensed LAStools and does not redistribute any of it. |
| [LASzip](https://github.com/LASzip/LASzip) | rapidlasso GmbH / Martin Isenburg and contributors | Apache-2.0 (the copy inside LAStools is covered by LAStools' LGPL-2.1) | LAZ compression and decompression, through LAStools. |
| [OpenOrienteering Mapper](https://github.com/OpenOrienteering/mapper) | The OpenOrienteering developers | GPL-3.0 | Opens and edits the `.omap` maps mapgen writes. mapgen reads the ISSprOM 2019 and ISOM 2017-2 symbol sets from your Mapper installation. The IOF owns the ISSprOM and ISOM standards themselves. |

## Python libraries

| Library | Licence | Used for |
|---|---|---|
| [Shapely](https://github.com/shapely/shapely) and [GEOS](https://libgeos.org/) | BSD-3-Clause; GEOS LGPL-2.1 | Geometry operations |
| [rasterio](https://github.com/rasterio/rasterio) and [pyogrio](https://github.com/geopandas/pyogrio), which bundle [GDAL](https://gdal.org/) | BSD-3-Clause, MIT; GDAL MIT | Raster and vector file I/O |
| [GeoPandas](https://github.com/geopandas/geopandas) | BSD-3-Clause | Feature tables |
| [pyproj](https://github.com/pyproj4/pyproj) and [PROJ](https://proj.org/) | MIT | Coordinate transforms (NZTM2000) |
| [NumPy](https://github.com/numpy/numpy) | BSD-3-Clause | Grids and lidar arrays |
| [lxml](https://github.com/lxml/lxml) | BSD-3-Clause | Reading and writing `.omap` XML |
| [ezdxf](https://github.com/mozman/ezdxf) | MIT | Reading pullauta's DXF output |
| [Requests](https://github.com/psf/requests) | Apache-2.0 | HTTP downloads |
| [Typer](https://github.com/fastapi/typer) | MIT | The `mapgen` command line |
| [platformdirs](https://github.com/tox-dev/platformdirs) | MIT | Per-user config and data folders |
| [PyYAML](https://github.com/yaml/pyyaml), [python-dotenv](https://github.com/theskumar/python-dotenv) | MIT, BSD-3-Clause | Area files and dev `.env` files |

Development tools: [uv](https://github.com/astral-sh/uv), [Ruff](https://github.com/astral-sh/ruff), [mypy](https://github.com/python/mypy), [pytest](https://github.com/pytest-dev/pytest), [hatch-vcs](https://github.com/ofek/hatch-vcs).

## Website

- Layout after the [REANNZ support docs](https://docs.nesi.org.nz/) ([source](https://github.com/nesi/support-docs), GPL-3.0). mapgen is not a REANNZ project.
- Colours: the Kākāpō palette from [Manu](https://github.com/G-Thomson/Manu) by Geoffrey Thomson, GPL-3.0.
- Built with [Zensical](https://zensical.org/), MIT.

## Data

Maps made with mapgen must credit their sources. The README's [Data credits](https://github.com/MattBixley/mapgen/blob/main/README.md#data-credits) section is the list to follow:

- Toitū Te Whenua LINZ: [LINZ Data Service](https://data.linz.govt.nz/), [LINZ Basemaps](https://basemaps.linz.govt.nz/), NZ Elevation and Topo50 layers, CC BY 4.0.
- Lidar from [OpenTopography](https://opentopography.org/), licensed by the regional or district council that commissioned it, via LINZ (CC BY 4.0). Cite each dataset's DOI.
- [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, ODbL.
- Council open data, credited on the map from each council config in `src/mapgen/resources/config/council/`.
- Department of Conservation: [DOC Tracks](https://doc-deptconservation.opendata.arcgis.com/) open data, including mountain bike grades, © Crown copyright, CC BY 4.0.

## Methods and references

mapgen's algorithms follow published work. The code comments cite these where they are used; `docs/research/` has the notes.

- Ø. D. Trier, "Automatic mapping of forest density from airborne LiDAR data", *Geodesy and Cartography* 41(2):49-65, 2015. [Article](https://journals.vilniustech.lt/index.php/GAC/article/view/2834). The NDVD vegetation density index, its thresholds and neighbourhood weights (`terrain/lidar_vege.py`, `terrain/lidar_grid.py`, `terrain/generalise.py`).
- G. Schaad, "Halbautomatische Extraktion bodennaher Vegetation aus Airborne Laserscanning-Daten als Grundlage für OL-Karten", UNIGIS MSc thesis, Salzburg, 2017. [PDF](https://unigis.at/files/Mastertheses/Full/103226.pdf). Vegetation generalisation (`terrain/generalise.py`).
- D. Petrovič, "Generating vegetation density maps for orienteering", *Proceedings of the ICA* 1, 2018. [PDF](https://ica-proc.copernicus.org/articles/1/92/2018/ica-proc-1-92-2018.pdf). Calibrated karttapullautin vegetation settings.
- [cassini](https://github.com/NicoRio42/cassini) by Nicolas Rio (the engine behind mapant.fr), GPL-3.0. Voxel thinning, normalised-convolution blur, vegetation generalisation and steep-rock detection (`terrain/lidar_grid.py`, `terrain/generalise.py`, `terrain/rock.py`).
- [Blaze](https://github.com/Trailblaze-Software/Blaze) by Trailblaze Software, GPL-3.0. The blocked-proportion vegetation density option (`terrain/lidar_vege.py`).
- Terje Mathisen, ["Lidar point clouds to orienteering base map"](http://tmsw.no/mapping/basemap_generation.html) and his LAStools workflow notes. Height bands, ground smoothing and the detail comparison in `docs/research/terje_lastools_workflow.md`.
- IOF Map Commission, *Best Practices for Sprint Mapping*, May 2025, CC BY-ND 4.0, hosted by [Swiss Orienteering](https://www.swiss-orienteering.ch/files/kommission_karten/Best_practices_for_sprint_mapping_May_2025.pdf). Sprint generalisation rules (`features/clean.py`, `features/merge.py`).
- IOF, *International Specification for Sprint Orienteering Maps* (ISSprOM 2019-2, Revisions 5 and 6), *International Specification for Orienteering Maps* (ISOM 2017-2, Revision 6, January 2024) and *International Specification for Mountain Bike Orienteering Maps* (ISMTBOM 2022, Revisions 3 and 4), CC BY-ND 4.0. Symbol rules, dimensions and minimum sizes, consulted and paraphrased (`rules/`, `features/compliance.py`). mapgen is not endorsed by the IOF.

If we have missed or mis-stated a credit, please [open an issue](https://github.com/MattBixley/mapgen/issues).
