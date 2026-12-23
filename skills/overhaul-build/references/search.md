# Search first: find the owner before you write

Every agent that writes code searches the tag index before it adds any function, type or other public item, private
helpers included. This file is the one owner of that instruction; briefs point here and copy none of it.

1. **Search by purpose**, in plain words, not by the name you would give it. Run the search command your brief prints,
   exactly as printed (it carries your run's trace settings). With no command in the brief:

   ```
   py -3 <overhaul-build scripts>/index_api.py <repo> --find "<purpose words>"
   ```

   No good hit: search again with a synonym (rotate: turn, spin) or the domain word.
2. **Narrow it** with filters added to the end of the same command; they combine:

   | Filter | Keeps |
   |---|---|
   | `--module M`, `--path "<glob>"` | one module; matching files |
   | `--kind K`, `--public`, `--private` | one kind of item; one visibility |
   | `--tag T` (repeatable) | items with the tag or a synonym of it |
   | `--sort score\|path\|name\|module`, `--top N` | the order; how many |
   | `--json` | the same hits as data |

   An unknown filter value is an error that lists the valid ones.
3. **Reuse what you find.** Call the owner, or extend it (a parameter, wider visibility). Never write a second copy
   under another name. Needed code in a file you do not own: hand back as your brief says.
4. **Raw grep only after that**, for an exact string, a call site or a body the index cannot show.
5. **Tag what you write** (`tags.md`, beside this file), so the next search finds it.

## The check

In an all-at-once run each search records one SEARCH event under your agent key. The driver's `searched` check refuses,
by name, an agent whose first new public item has no search of its own before it. A search without the brief's
settings records nothing, so it does not count. In a cloud session, commit the trace folder the brief names.
