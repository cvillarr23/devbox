# telemetry-ingest

`catalog.json` is the telemetry catalog as JSON, generated from `app/devbox/store/telemetry_catalog.py` for a validator outside devbox. Don't edit it by hand. After changing the catalog, run:

```sh
python app/devbox/store/telemetry_catalog.py --json --markdown
```

The public ingest service that would import it is parked. See [Parked: the public pipeline](../docs/design/telemetry.md#parked-the-public-pipeline). Today the collector gateway validates pushes with the Python module itself.
