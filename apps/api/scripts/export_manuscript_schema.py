"""Export the canonical Pydantic contract for web and mobile consumers."""

import argparse
import json
from pathlib import Path

from studio.manuscript.models import BookManifest


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUTPUT = ROOT / "packages" / "contracts" / "manuscript-v1.schema.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    schema = BookManifest.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()

