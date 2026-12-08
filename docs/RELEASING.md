# Releasing ASX Shorts

The [publish workflow](../.github/workflows/publish.yml) builds a wheel and source distribution when a `v*` tag is pushed. It uploads both files to TestPyPI via Trusted Publishing. Stable tags also publish to PyPI through the `pypi-release` environment.

## Configure Trusted Publishing

On each package index, register a GitHub Actions publisher for owner `ay-mich`, repository `asxshorts`, and workflow filename `publish.yml`. Set the environment to `pypi-release` on PyPI and leave it blank on TestPyPI. Approval rules for the stable job are managed in the GitHub `pypi-release` environment. [PyPI Trusted Publisher setup](https://docs.pypi.org/trusted-publishers/adding-a-publisher/)

## Prepare the release

1. Confirm the main branch is passing CI. Review the changes since the previous tag.
2. Update the changelog and keep `[project].version` and `[tool.commitizen].version` in `pyproject.toml` in sync with `__version__` in `src/asxshorts/__init__.py`.
3. Run `uv lock` and include the updated lockfile.
4. Build and check the distribution locally.

   ```bash
   uv build
   uv run --locked --extra dev twine check --strict dist/*
   ```

5. Merge the release commit into `main`. Tag that commit and push the tag explicitly.

   ```bash
   tag=vX.Y.Z
   git switch main
   git pull --ff-only
   git tag -a "$tag" -m "Release $tag"
   git push origin "refs/tags/$tag"
   git ls-remote --exit-code --tags origin "refs/tags/$tag"
   ```

For a release candidate, use a version such as `X.Y.Zrc1` and a matching tag `vX.Y.Zrc1`. The tag publishes to TestPyPI and skips the stable PyPI job.

## Verify and document the release

Check the [publish workflow runs](https://github.com/ay-mich/asxshorts/actions/workflows/publish.yml) for the exact tag. If GitHub requests an environment approval for a stable release, review the tag and build before approving. Verify the installed stable CLI from a fresh environment.

```bash
version=X.Y.Z
uvx --from "asxshorts==$version" asxshorts version
```

After verifying the package, create a GitHub Release from the tag with the matching changelog notes. `gh release create --verify-tag` requires an existing remote tag and leaves package publishing tied to the original tag push.

If publishing fails with a 403, check the publisher's repository, workflow filename, and environment on the affected index. For a broken published artifact, yank the affected version if needed and publish a corrected patch version.
