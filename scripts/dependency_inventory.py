"""Exact installed runtime/browser inventory with actual upstream attribution."""

import importlib.metadata as metadata
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
records = {
    "pythonRuntime": [],
    "pythonDevelopment": [],
    "browserProductionGraph": [],
    "browserDevelopmentGraph": [],
}
runtime_names = {
    n
    for n, _ in re.findall(
        r"^([A-Za-z0-9_.-]+)==([^\s\\]+)", (ROOT / "requirements.lock").read_text(), re.M
    )
}
notices = [
    "Crosswalk 1.0 — third-party attribution",
    "Original source/UI/synthetic inputs: MIT, copyright 2026 SemmAlexx. Dependencies retain their own upstream terms. No Python environments, dependency binaries, SQLite binaries, node_modules or toolchains are redistributed in source releases. The static viewer bundles the browser runtime listed below.",
]
for name, version in re.findall(
    r"^([A-Za-z0-9_.-]+)==([^\s\\]+)", (ROOT / "requirements-dev.lock").read_text(), re.M
):
    d = metadata.distribution(name)
    assert d.version == version
    license = (
        d.metadata.get("License-Expression")
        or d.metadata.get("License")
        or ", ".join(
            x.split(" :: ")[-1]
            for x in d.metadata.get_all("Classifier", [])
            if x.startswith("License ::")
        )
    )
    files = [
        d.locate_file(p)
        for p in d.files or []
        if ".dist-info/" in str(p)
        and any(s in str(p).lower() for s in ["license", "notice", "copying"])
    ]
    texts = [p for p in files if p.is_file()]
    assert license or texts, "Missing license declaration: " + name
    records["pythonRuntime" if name in runtime_names else "pythonDevelopment"].append(
        {
            "name": name,
            "version": version,
            "license": license or "See upstream license texts",
            "upstream": "https://pypi.org/project/" + name + "/" + version + "/",
        }
    )
    notices += [
        "\n" + "=" * 70,
        name + " " + version,
        "License declaration: " + (license or "See upstream texts"),
        *[p.read_text(errors="replace") for p in texts],
    ]
lock = json.loads((ROOT / "frontend/package-lock.json").read_text())
for key, p in lock["packages"].items():
    if not key:
        continue
    if p.get("dev"):
        assert p.get("license"), "Missing development license declaration: " + key
        records["browserDevelopmentGraph"].append(
            {
                "name": key.split("node_modules/")[-1],
                "version": p["version"],
                "license": p["license"],
            }
        )
        continue
    name = key.split("node_modules/")[-1]
    folder = ROOT / "frontend" / key
    files = [
        x
        for x in folder.iterdir()
        if x.is_file() and x.name.lower().startswith(("license", "copying", "notice"))
    ]
    assert files, "Missing browser license text: " + name
    records["browserProductionGraph"].append(
        {
            "name": name,
            "version": p["version"],
            "license": p.get("license"),
            "packageIntegrity": p.get("integrity"),
        }
    )
    notices += [
        "\n" + "=" * 70,
        "Browser production dependency: " + name + " " + p["version"],
        *[x.read_text(errors="replace") for x in files],
    ]
notices += [
    "\n" + "=" * 70,
    "SQLite is provided by the operator Python installation; its code is in the public domain. No SQLite binary is included. https://www.sqlite.org/copyright.html",
    "Python and Node/npm are external operator-provided toolchains, not redistributed. Exact development dependencies are pinned in requirements-dev.lock and frontend/package-lock.json.",
]
(ROOT / "docs/DEPENDENCY_INVENTORY.json").write_text(json.dumps(records, indent=2) + "\n")
(ROOT / "THIRD_PARTY_NOTICES.txt").write_text("\n\n".join(notices) + "\n")
print({k: len(v) for k, v in records.items()})
