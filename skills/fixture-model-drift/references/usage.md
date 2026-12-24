# fixture-model-drift Usage & Limitations

## Command

```bash
python3 -I skills/fixture-model-drift/scripts/fixture_model_drift.py \
  --root <dir> [--map ClassName=rel/fixture.json]... [--fail-on-issue] [--max-files 300] [--json]
```

## Supported Model Kinds (AST-Only, No Imports Executed)
- `@dataclass` / `@dataclasses.dataclass`
- `TypedDict` (respects `total=False`, `Required[...]`, and `NotRequired[...]`)
- Pydantic `BaseModel` subclasses

## Pairing Order
1. Explicit repeatable `--map ClassName=rel/path.json`.
2. Top-level `"__model__": "ClassName"` field inside a JSON object.
3. Snake-case filename prefix matching a known model class (e.g., `order_item.json` or `order_item_valid.json` -> `OrderItem`).

## Rules Checked
- `MISSING_REQUIRED_KEY`: Required model field absent from fixture object.
- `UNKNOWN_FIXTURE_KEY`: Fixture key not declared on the model (`__model__` is ignored).
- `TYPE_MISMATCH`: Primitive/container mismatch (`bool` is rejected for `int`/`float`; `int` is accepted for `float`; `Any` skips checking).

## Exit Codes
- `0`: Completed (and zero issues if `--fail-on-issue` is set).
- `1`: One or more drift findings when `--fail-on-issue` is set.
- `2`: Invalid arguments, unknown `--map` model/file, binary/oversized file, or malformed JSON.

## Limitations
- Does not evaluate dynamic validators, field aliases, inheritance across modules, or nested custom model fields.
- Read-only; never imports or executes Python code.
