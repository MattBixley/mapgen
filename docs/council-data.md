# Council data

Council open data is configured in `src/mapgen/resources/config/council/<name>.yaml`:

- **Councils:** Dunedin, Queenstown Lakes, Central Otago, Christchurch, Wellington, Hutt, Upper Hutt, New Plymouth, Tauranga, Hamilton, Palmerston North, Nelson, Tasman, Waitaki, Mackenzie, Selwyn, Waimakariri and Auckland.
- **Also:** University of Otago campus trees.
- **Adding a council:** write a config with its `districts:` name, its layers, and a `classes:` mapping. See [the LINZ and council layer notes](https://github.com/MattBixley/mapgen/blob/main/docs/research/linz_vector_layers.md) §6. No rule changes are needed.
- **Layer `title`:** give each layer the name the portal publishes for it. Before downloading, mapgen checks the layer ID against the service's layer list. If the council has renumbered its layers, mapgen fetches the layer that carries the title, and report.md says which URL to update. If no layer carries the title, the config is skipped and report.md says why, rather than quietly fetching the wrong layer or nothing.
