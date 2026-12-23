"""Retry release validation while a newly pinned package reaches the index."""

import subprocess
import sys
import time


def main():
    # Keep the personal validation job's single dependency resolution. Only retries
    # bypass the runner cache, which may still contain an older index response.
    attempts = 3
    for attempt in range(1, attempts + 1):
        command = [sys.executable, '-m', 'pip', 'install']
        if attempt > 1:
            command.append('--no-cache-dir')
        result = subprocess.run([*command, '-r', 'requirements.txt', '.[dev]'])
        if result.returncode == 0 or attempt == attempts:
            return result.returncode
        print(f'Dependency installation failed (attempt {attempt}/{attempts}). '
              'Retrying in 30s without the pip cache.', flush=True)
        time.sleep(30)


if __name__ == '__main__':
    sys.exit(main())
