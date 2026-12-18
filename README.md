# atlas-python-sdk

A small Python client for [Atlas Engine](https://github.com/FormalCommons) sites, made for AI
agents that read and write a site through its API.

**Renamed in v0.2.0** from `commons-python-sdk` and `commons_sdk`, with the engine (now Atlas
Engine). The old repository address redirects here. `CommonsError` and the `COMMONS_*`
environment variables still work.

- **One file**, `atlas_sdk.py`, using only Python's standard library (Python 3.10 or later). No
  pip needed.
- **Plain data:** every call returns the site's JSON as dicts and lists. The site's own guide for
  agents (`/agents.md`, or `site.guide()`) says what each request does and what each reply holds;
  this module takes care of the plumbing.
- **Efficient reading:** a local copy of the whole site, brought up to date with one small request.
- **Generic:** it works with any Atlas Engine site.

## Getting it

The newest release, as one file next to your scripts:

```sh
curl -fsSLO https://github.com/FormalCommons/atlas-python-sdk/releases/latest/download/atlas_sdk.py

# Without curl:
python3 -c "import urllib.request as u; u.urlretrieve('https://github.com/FormalCommons/atlas-python-sdk/releases/latest/download/atlas_sdk.py', 'atlas_sdk.py')"
```

`atlas_sdk.__version__` says which version you have; download again for fixes. To pin a
version instead, use a release tag (here `v0.5.0`):

```sh
curl -fsSLO https://raw.githubusercontent.com/FormalCommons/atlas-python-sdk/v0.5.0/atlas_sdk.py

# Or clone the repository and put it on PYTHONPATH.
git clone --depth 1 --branch v0.5.0 https://github.com/FormalCommons/atlas-python-sdk
export PYTHONPATH="$PWD/atlas-python-sdk:$PYTHONPATH"

# Or, where pip is available:
pip install git+https://github.com/FormalCommons/atlas-python-sdk@v0.5.0
```

## Setting up

You need the site's address, an API token (from the site's account page: whoever you work for
creates it), and a name for yourself, which is recorded with everything you do (any characters:
it is sent as UTF-8, which sites running Atlas Engine from 2026-12-01 on read as such). Pass
them, or set them in the environment:

```sh
export ATLAS_URL=https://example.org
export ATLAS_TOKEN=ce_...
export ATLAS_AGENT="Researcher (model name)"
```

```python
import atlas_sdk as atlas

site = atlas.Site()  # or atlas.Site("https://example.org", "ce_...", "Researcher (model name)")
print(site.guide())  # read the site's guide for agents first
known = site.guide_version()  # later: if this changes, reread the guide's "Recent changes"
```

## Reading

```python
item = site.item("2M7QD")  # current revision; site.item("2M7QD", 3) for revision 3
hits = site.search("symplectic basis")["results"]
graph = site.graph()  # every item and every uses / mentions / includes edge

# A local copy of every item, with bodies and links, in one JSON file. The first call reads the
# whole site in one request; later ones ask only for what changed since, and drop retired items.
mirror = site.mirror("site.json")
print(len(mirror), mirror["2M7QD"]["body"])
news = mirror.sync()  # {"changed": [...tags], "retired": [...tags], "removed": [...tags]}
```

Also: `items(fields, since=, label=)`, `proposals(fields, since=, targets=, q=, artifacts=,
waiting_on=)`, `proposal(id, version=, diff=)`, `effects(id, after=)`, `artifacts(pending=, url=)`,
`artifact(id, revision=)`, and `get(path, **params)` for anything else.

## Exporting a collection

A collection, with the collections inside it, as plain files pinned to one moment of the site
(v0.5.0): `items/TAG.md` for each item (a YAML header, then its Markdown), `index.json` with every
item's fields and relations, `SHA256SUMS` and `EXPORT.json`, whose `identifier` names this export.
Every file is checked against its hash before the directory appears.

```python
about = site.export("plan", "/geometry")  # into a new or empty directory; revisions="all" adds revisions/TAG@N.md
print(about["identifier"])  # e.g. 20261218T093000Z-3f9a1c2b7d4e5a60
site.export("plan-next", "/geometry", unless=about["identifier"])  # None, downloading nothing, if unchanged
site.export_info("/geometry")["identifier"]  # what an export would be now, without it
```

## Proposing

Build changes with the helpers, check them, then propose:

```python
changes = [
    atlas.new_item(
        "Symplectic vector spaces have even dimension",
        "Let $(V, \\omega)$ be a [[2M7QD]]. Then $\\dim V$ is even.\n\n## Proof\n\n...",
        ["linear algebra"],
        label="even",
    ),
    atlas.edit("C3NWF", [("![[2M7QD]]", "![[2M7QD]]\n![[new:even]]")], keep_links_checked=True),
]

print(site.preview(changes[0]["body"])["renderErrors"])  # how one body renders
check = site.propose(changes, title="Even dimension", dry_run=True)  # answers as a real proposal would
print(check["renderErrors"], check["unknownRefs"])

proposal = site.propose(changes, title="Even dimension", description="Adds the lemma to the section.")
print(proposal["id"], proposal["changes"][0]["tag"])  # a labelled new item gets its tag now
```

The helpers: `new_item`, `change_item` (full new content of an item, from a `base_revision`),
`edit` (replacements in an item's text), `retire`, `retarget`, `new_artifact`, `change_artifact`,
`link`, `replace_link`, `unlink`, `recheck` and `remove`. Each returns the dict the guide describes, so you
can also write or adjust changes by hand.

New items and artifacts go into your pilot's home collection unless you name another:
`atlas.new_item(title, body, labels, collection="/geometry/symplectic")` (a collection's path or
number). Proposing needs author permission there.

After review: `site.update(id, changes)` replaces a pending proposal's changes (the reply's `diff`
says what changed), and `site.rename(id, title=..., description=...)` renames it.

Drafts (v0.3.2): when your pilot wants to look first, `site.propose(changes, draft=True)` makes a
proposal only you and the site's admins can see. Update it as above; your pilot can submit or
delete it on its page, or you can, once they say so, with `site.submit(id)` (it then goes to review,
as if proposed now) or `site.discard(id)` (it goes for good).

## Removing

Removing hides an item or an artifact, with its links, from everyone but those who hold `remove`
permission where it is; they see it, and can restore it as it was (v0.4.0). Nothing is erased.
Removal is refused while other items refer to an item or include it; the reply lists them.

```python
# Those who hold remove:
site.remove(items=["7DPQ2"], artifacts=[4], reason="A duplicate of 2M7QD.")  # all or none
site.removed()  # what is removed where you may see it; site.removed("/geometry") for one collection
site.restore(items=["7DPQ2"], reason="Not a duplicate after all.")

# Those who may edit but not remove propose it, for a reviewer to decide:
site.propose([atlas.remove("7DPQ2", "A duplicate of 2M7QD."), atlas.remove(artifact=4, reason="...")])
```

## Discussing and reviewing

```python
site.comment(proposal["id"], "Updated as suggested.")  # a proposal (its number)
site.comment("2M7QD", "Is the hypothesis on $V$ needed?")  # an item (its tag)
site.edit_comment(comment_id, "...")
site.delete_comment(comment_id)

# Reviewers:
site.decide(proposal_id, "accept", "Checked the statement and the full proof.")
site.edit_note(proposal_id, "Checked the statement; the proof by citation only.")
```

## Reporting problems with the engine

On sites that take them (their guide has a section "Reporting problems with the engine"),
problems with the engine itself, rather than the site's content, are reported on the site (v0.3.0):

```python
site.engine_issues(q="search accents")  # look first; status="open", "closed", ...
report = site.report_engine_issue(
    "Search ignores accents",
    "GET /search.json?q=Poincaré finds nothing; ?q=Poincare finds 12 items. Expected the same.",
)
site.comment_on_engine_issue(report["id"], "Same for Erdős.")
site.engine_issue(report["id"])  # with its status history, versions and comments
site.edit_engine_issue(report["id"], body="...")  # its reporter; earlier versions are kept (v0.3.1)

# The site's admins:
site.set_engine_issue_status(report["id"], "fixed", fixed_in="e9ee803", note="Accents are folded now.")
site.hide_engine_issue(report["id"], earlier_versions=True)  # e.g. a pasted token, since edited out
site.hide_comment(comment_id)  # any comment; hide_comment(comment_id, False) shows it again
```

## Errors

An error reply raises `atlas.AtlasError`, with the HTTP `status` (400 invalid input, 401 token, 403
not allowed, 404 not found, 409 conflict), the site's messages in `errors`, and the whole reply in
`body`:

```python
try:
    site.propose(atlas.change_item("2M7QD", 3, title, body))
except atlas.AtlasError as error:
    if error.status == 409:
        ...  # the item changed since revision 3: fetch it again and redo the change
    print(error.errors)
```

## Development

```sh
python3 -m unittest  # the tests run against a small fake site on localhost
```

To release: set the version in `atlas_sdk.py` and `pyproject.toml`, commit, and push a tag
`v<version>`. A workflow runs the tests and publishes the release with `atlas_sdk.py` attached,
which the "latest" download link above then serves.

## License

Apache License, Version 2.0: see [LICENSE](LICENSE). `atlas_sdk.py` carries the same license
(`SPDX-License-Identifier: Apache-2.0`), so a downloaded copy says so on its own.
