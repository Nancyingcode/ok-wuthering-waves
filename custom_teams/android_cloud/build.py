"""Build the two local Character Code import archives."""

import json
import zipfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent


def build(folder, destination):
    manifest = json.loads((folder / 'team.json').read_text(encoding='utf-8'))
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"{folder.name}_android_cloud_{manifest['version']}.zip"
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name in ['team.json', *(f'{member}.py' for member in manifest['team'])]:
            archive.write(folder / name, name)
    return path


if __name__ == '__main__':
    for source in SOURCE.glob('*/team.json'):
        print(build(source.parent, SOURCE.parents[1] / 'dist'))
