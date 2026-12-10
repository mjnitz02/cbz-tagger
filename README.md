# CBZ-Tagger
[![Release](https://img.shields.io/github/v/release/mjnitz02/cbz-tagger?label=release)](https://github.com/mjnitz02/cbz-tagger/releases)
[![Container](https://img.shields.io/badge/ghcr.io-cbz--tagger-2496ED?logo=docker&logoColor=white)](https://github.com/mjnitz02/cbz-tagger/pkgs/container/cbz-tagger)
[![CI](https://img.shields.io/github/actions/workflow/status/mjnitz02/cbz-tagger/pull-request-tests.yml?branch=main&label=ci)](https://github.com/mjnitz02/cbz-tagger/actions/workflows/pull-request-tests.yml)
[![License](https://img.shields.io/github/license/mjnitz02/cbz-tagger)](LICENSE.txt)
![Python](https://img.shields.io/badge/python-3.13-3670A0?logo=python&logoColor=ffdd54)


CBZ Tagger cleans up, tags and organizes comic and manga files in CBZ format.

CBZ files come from all over the place: digital storefronts, personal scans, older archives. Most of them don't work
well in a library reader. The metadata is missing or wrong, there's no usable cover, the author and artist aren't
recorded, and the files aren't laid out the way readers such as [Komga](https://komga.org/) expect. The result is a
library that is hard to browse and sorts badly.

CBZ Tagger matches each series against a public metadata database and rewrites the files so they're consistent:

- **ComicInfo.xml** is written into every file. It fills most of the fields in the
  [ComicRack metadata format](https://anansi-project.github.io/docs/category/schemas): series and alternate titles,
  volume and chapter numbers, chapter count, release date, authors and artists, genres, summary, language and age
  rating.
- **Cover art** for the right volume is fetched and embedded in each file.
- **Library layout**: files are renamed and filed into one folder per series, named
  `<title> {mdx-<series id>}/<title> - Chapter 012.cbz`. The ID in the folder name is how CBZ Tagger recognises a
  series, so you can rename a folder's title and it still finds it. Titles are kept to letters, numbers, spaces,
  commas and hyphens, and shortened to 75 characters. Readers such as Komga take the real title from ComicInfo.xml.
- **Series metadata**, including publication status, is also written as a Mylar-style `series.json`, which Komga
  and other tools can read.
- **Metadata refresh**: series in your catalog are re-checked on a schedule, so status changes, new volume
  information and new covers carry through to files you have already imported.

CBZ Tagger ships with a web UI (React, served by the same container on port `8080`) for browsing your catalog,
adding series, and managing configuration. A command line interface is also available for scripted or one-off use.

### Scope

CBZ Tagger is a library organizer. It doesn't host, index or distribute any content, and it is intended for files
you have the right to keep. Please respect the terms of any service you use it with and the copyright laws where
you live.

**If you discover issues while using CBZ Tagger, please feel free to file an issue in github. This helps to improve
the code base and keep the tool functional and reliable!**

## Usage

CBZ tagger is best run as a docker image. It is published to the
[GitHub Container Registry](https://github.com/mjnitz02/cbz-tagger/pkgs/container/cbz-tagger) and can be installed
with `docker pull ghcr.io/mjnitz02/cbz-tagger:latest`. CBZ Tagger can be run locally through
python by executing `python cbz-tagger/run.py` and specifying the environment variables defined below. If no variables
are specified everything will be run in the root directory of the project. Because CBZ Tagger is designed to run
continuously 24/7, it is recommended to run it as a docker container on some sort of always on infrastructure (e.g. a
home server). CBZ Tagger is developed and tested primarily using Unraid, but should work on any docker compatible
system.

>[!NOTE]
>Unless a parameter is flaged as 'optional', it is *mandatory* and a value must be provided.

>[!WARNING]
>v6.0.0 changes the library layout and is not backwards compatible. Series are written to new ID-tagged folders
>(see **Library layout** above), and folders created by earlier versions are not recognised or moved.

>[!IMPORTANT]
>As of v5.2.0 images are published to `ghcr.io/mjnitz02/cbz-tagger`. The old Docker Hub repository
>(`mjnitz02/cbz_tagger`) is deprecated and will not receive new releases — update your image reference to keep
>getting updates.

### docker-compose (recommended, [click here for more info](https://docs.linuxserver.io/general/docker-compose))

A ready-to-edit file is provided in the repo as
[`docker-compose.example.yaml`](docker-compose.example.yaml). Copy it to `docker-compose.yaml`, adjust the volume
paths, and run `docker compose up -d`.

```yaml
---
services:
  cbztagger:
    image: ghcr.io/mjnitz02/cbz-tagger:latest
    container_name: cbztagger
    restart: unless-stopped
    environment:
      - TIMER_DELAY=43200
      - PROXY_URL=http://proxy:3128
      - PUID=1000
      - PGID=1000
      - UMASK=002
    volumes:
      - /path/to/cbz_tagger/config:/config
      - /path/to/import:/scan
      - /path/to/storage:/storage
    ports:
      - 8080:8080
```

### docker cli ([click here for more info](https://docs.docker.com/engine/reference/commandline/cli/))

```bash
docker run -d \
  --name=cbztagger \
  -e TIMER_DELAY=43200 \
  -e PROXY_URL=http://proxy:3128 \
  -e PUID=1000 \
  -e PGID=1000 \
  -e UMASK=002 \
  -v /path/to/cbz_tagger/config:/config \
  -v /path/to/import:/scan \
  -v /path/to/storage:/storage \
  ghcr.io/mjnitz02/cbz-tagger:latest
```

### Unraid

A container template is kept in the repo at [`unraid-template.xml`](unraid-template.xml). It is not published to
Community Applications, so add it manually: on the Unraid **Docker** tab choose **Add Container**, then paste the
following into the *Template* field:

```
https://raw.githubusercontent.com/mjnitz02/cbz-tagger/main/unraid-template.xml
```

The template pre-fills the ports, paths and environment variables described below, defaulting `PUID`/`PGID` to
Unraid's `nobody`/`users` (99/100). Point **Scan** and **Storage** at the shares you use for imports and your
tagged library.

## Parameters

Containers are configured using parameters passed at runtime (such as those above). These parameters are separated by
a colon and indicate `<external>:<internal>` respectively. For example, `-p 8080:80` would expose port `80` from
inside the container to be accessible from the host's IP on port `8080` outside the container.

|       Parameter       | Function                                                                                                    |
|:---------------------:|-------------------------------------------------------------------------------------------------------------|
|    `-p 8080:8080`     | WebUI                                                                                                       |
| `-e TIMER_DELAY=43200` | The default number of seconds to wait between scans.<br/>It is recommended to set this to at least several hours. |
|  `-e PROXY_URL=None`  | Specify the URL of the http proxy.<br/>All requests will be redirected, proxy must be available if defined.      |
|    `-e PUID=1000`     | for UserID - see below for explanation                                                                      |
|    `-e PGID=1000`     | for GroupID - see below for explanation                                                                     |
|    `-e UMASK=002`     | File mode creation mask for everything written to `/storage`.<br/>`002` gives directories `775` and files `664`; `022` gives `755`/`644`. |
|    `-e TZ=Etc/UTC`    | specify a timezone to use, see this [list](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones#List). |
|     `-v /config`      | Persistent config files                                                                                     |
|      `-v /scan`       | Path to scan for new files that will be imported on scan.                                                   |
|     `-v /storage`     | Path to store all processed files.                                                                          |

### User / Group Identifiers

When using volumes (`-v` flags), permissions issues can arise between the host OS and the container, we avoid this issue by allowing you to specify the user `PUID` and group `PGID`.

Ensure any volume directories on the host are owned by the same user you specify and any permissions issues will vanish like magic.

In this instance `PUID=1000` and `PGID=1000`, to find yours use `id your_user` as below:

```bash
id your_user
```

`PUID`, `PGID` and `UMASK` apply to `/storage` only. That directory is your library — it is shared with readers and
other containers, so everything written there is given the ownership and mode you specify. `/config` holds the
container's own database and cover cache and is left owned by whoever the container runs as.

>[!NOTE]
>Before v5.2.0 `UMASK` was read but never applied, so directories were always created `755` regardless of what you
>set, and ownership was only applied to directories at the moment they were created. Existing folders are now
>re-checked as the library is processed, so a library with wrong permissions will heal itself over subsequent scans
>rather than needing a manual `chown -R`.

## Development and Contributions
Development and contribution to the project is welcome. Please feel free to fork the project and submit a pull request.
There are a variety of [Task](https://taskfile.dev) commands designed to make development easier; run `task`
on its own to list them all. Additionally, the codebase features a comprehensive suite of unit and integration tests. These are all designed to be run using `pytest`. The integration
tests will allow you to execute commands against the backend by mocking the docker environment. This is useful for
testing the API and ensuring that the code is functioning as expected.

All code contributions should contain sufficient test additions to the codebase. This is to ensure that the code is
maintainable and that new features do not break existing functionality.

### Requirements
- Docker (https://docs.docker.com/engine/install/)
- uv (https://docs.astral.sh/uv/getting-started/installation/)
- Task, optional (https://taskfile.dev). It is pinned in the dev dependencies, so `uv run task <name>` always works;
  `uv tool install go-task-bin` puts a bare `task` on your PATH.
- Python 3.13 (https://www.python.org/downloads/)

### Environment setup
You can set up the environment using `uv` to create a virtual environment. This will allow you to install the
required dependencies without affecting your system Python installation.
```shell
task install
```

You can also install the git hooks to ensure that code is formatted correctly and passes linting checks before
committing. They run with [prek](https://prek.j178.dev/), which is installed by `task install`.
```shell
task pre-commit-install

# Run every hook against the whole tree
task pre-commit
```

### Running tests
```shell
# Run the full test suite locally and in Docker
task test

# Run unit tests only (locally or in Docker)
task test-unit
task test-unit-docker

# Anything after `--` is passed to pytest
task test-unit -- -k tagger -x

# Run integration tests only (locally or in Docker)
task test-integration
task test-integration-docker
```

### Run CBZ Tagger docker locally
```shell
task run-docker
```
