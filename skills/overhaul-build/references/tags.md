# Search tags: tag every public item as you write it

Every builder tags its work while writing it, so anyone finds any function by searching plain words ("math, solver,
tangent"), synonyms included. This file is the one description of the format; briefs point here and copy none of it.

## The format

One `tags:` line in the doc comment of each public item you add or change (functions, methods, classes, structs,
enums, traits, types, interfaces, macros; not consts, statics or tests):

```rust
/// Fits an arc tangent to two lines with the given radius.
///
/// tags: tangent, arc, fillet, geometry, math, curve, circle, solver, two lines, radius, round corner
pub fn tangent_arc(a: Line, b: Line, r: f64) -> Option<Arc> {
```

```python
def save_project(project, path):
    """Write the project to disk atomically.

    tags: save, file, io, write, persist, store, export, project, disk, atomic
    """
```

- Comma-separated; a tag may be several words ("round corner"). Case and plurals do not matter; repeats count once.
- 8 to 20 distinct tags, chosen by the rules below.
- The line is search data, not prose: the index keeps it out of the item's doc text and its duplicate scoring.
- Changing an untagged public item (its doc, signature or body) means tagging it in the same commit.

## Choosing tags

- Cover, in this order: what it does (verbs), the domain, the math or algorithm, its inputs and outputs, and the
  synonyms a searcher would type (rotate: spin, turn, revolve).
- Search already reads the item's name and doc text. Tags earn their place by adding the words that are NOT there: how
  someone who has never seen this code would ask for it.
- Take terms from the vocabulary first (`overhaul-build/vocabulary.toml`, plus the project's `spec/vocabulary.toml`
  if it has one). New terms are allowed: the check lists them, and recurring ones are added to the vocabulary.
- Every tag must be true of this item, not only of its file or module. A wrong tag is worse than a missing one.
- No filler: words that fit any code (function, method, helper, utility, data, value, code, struct, type, object,
  implementation), the language's name, or the item's own name repeated as a tag.

## Tags written after the fact

An existing item with no `tags:` line can have its tags in `spec/tags/<module>.jsonl` instead, one record per line
(`tags.py` is the only reader and writer; never edit by hand). `tagger.py` writes them with a model, following
"Choosing tags" above. An item's own `tags:` line wins over its record.

```
py -3 <overhaul-build scripts>/tagger.py status [repo]
py -3 <overhaul-build scripts>/tagger.py fill <repo> [--modules a,b] [--private] [--limit N] [--jobs 6] [--model M]
```

Run one `fill` per module at a time. It stops at a usage limit with every finished batch saved; run the same command
again to go on.

## The check

The push check refuses a push when a new or changed public item has fewer than 8 or more than 20 tags, naming each item:

```
py -3 <overhaul-build scripts>/tags.py --check-diff <base> [repo]
src/geo.rs:12 tangent_arc: 3 tags, need 8 to 20 (its doc comment's `tags:` line: ...)
TAGS REFUSED 1
```

Run it yourself before you push; the push doors run the same script. Brevity's comment-share, line and function-length caps skip the one tag line of an item this check judges
(`tags.tag_lines`; it bounds it); fit the rest of a file under its caps, never by cutting tags.
