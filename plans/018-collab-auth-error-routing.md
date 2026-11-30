# Plan 018: Route 401/403 to the auth handler on the collaboration pages and the Explain modal

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.

> **Drift check (run first)**: `git diff --stat 3fb63aa0..HEAD -- src/ui/pages/collaboration_network/callbacks/filter.py src/ui/pages/collaboration_network_ego/callbacks/filter.py src/ui/components/collaboration_explain.py tests/`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `3fb63aa0`, 2026-11-30

## Why this matters

Three UI call sites added or exercised by the collaboration-explain feature
catch `ApiError` and render a generic message, so an expired session (HTTP 401)
never reaches the app-wide login redirect, and a role refusal (403) is shown as
a transient failure rather than a permission alert. Everywhere else in the app
(≈35 call sites) these two statuses are routed through
`ui.components.permission_errors.handle_api_error`, which schedules the Keycloak
login redirect for 401 and returns a permission alert for 403.

The concrete cost: a user whose session expires while they are on a
collaboration page sees "An unexpected error occurred." or "Could not load the
explanation. Please try again." — forever, because retrying with a dead session
can never succeed. The search page, by contrast, redirects them to log in. This
plan makes the three collaboration call sites behave like the rest of the app.

This is a small, mechanical alignment with an existing, tested convention. There
is no new mechanism to design.

## Current state

### The convention: `handle_api_error`

`src/ui/components/permission_errors.py:67-88` is the single seam:

```python
def handle_api_error(exc: ApiError, action: str, *, current_path: str | None = None) -> Any:
    """Return the UI element(s) for *exc*, or re-raise for the caller to handle.

    - ``AuthExpiredError`` -> schedule a login redirect, return ``no_update``.
    - ``PermissionDeniedError`` -> the permission alert for *action*.
    - anything else -> re-raise, so the page's existing handler keeps its
      current behaviour.
    """
    if isinstance(exc, AuthExpiredError):
        set_auth_redirect(current_path or "/app/")
        return no_update
    if isinstance(exc, PermissionDeniedError):
        return create_permission_denied_alert(action)
    raise exc
```

The two exception types are real subclasses of `ApiError`, produced by
`api_client._with_auth_subclass` (`src/ui/api_client.py:144-164`) for status
401 / 403 — so a bare `except ApiError` clause *does* catch them, which is
exactly why they are currently swallowed. `set_auth_redirect`
(`permission_errors.py:41-47`) writes the `auth-redirect` store, which a
clientside callback wired at `src/ui/layout.py:376` turns into a `dcc.Location`
`href` change. The store and location are mounted at `src/ui/layout.py:176-177`.
**The redirect mechanism already works app-wide; these call sites simply never
call it.**

### The exemplar to copy

`src/ui/pages/search.py` does it correctly, in a many-output callback. Its
handler, at `search.py:1179-1184`:

```python
    except (AuthExpiredError, PermissionDeniedError) as exc:
        alert = handle_api_error(exc, "run this search")
        return (
            alert, "", _empty_header, _empty_pagination,
            "Page 1", True, True, 1, last_query_params or {},
        )
```

Note the shape: the auth clause comes **first**, returns the full tuple (with
`handle_api_error`'s return — either an alert component or `no_update` — in the
banner slot), and the page's own `except Exception` clause stays below it to keep
its existing messages.

`src/ui/pages/settings/user_management/callbacks.py:79-81` shows the
`current_path=` variant:

```python
    except AuthExpiredError as exc:
        handle_api_error(exc, _ACTION, current_path=_CURRENT_PATH)
        raise PreventUpdate from exc
```

with `_CURRENT_PATH = "/app/settings/user-management"` defined at module level
(`user_management/callbacks.py:32`).

### The three defective call sites

**(1) Org collaboration page loader** —
`src/ui/pages/collaboration_network/callbacks/filter.py`. The callback is
declared at `filter.py:66-75` with **six** outputs
(`collab-elements-store.data`, `collab-cytoscape.layout`, `collab-banner.children`,
`collab-banner.style`, `collab-empty-state.style`, `collab-loading-state.data`)
and its body ends (`filter.py:150-163`):

```python
    except CollaborationDataUnavailable as exc:
        # Query ran cleanly but there is nothing to draw. Distinct from the
        # ValueError branch below, which is a genuine settings problem.
        logger.info(f"[COLLAB-PAGE] No collaborations: {exc}")
        return [], _COLLABORATION_LAYOUT, [_data_unavailable_banner(config)], show, hide, False

    except ValueError as exc:
        logger.warning(f"[COLLAB-PAGE] Invalid settings: {exc}")
        return [], _COLLABORATION_LAYOUT, [_error_banner(describe_config_error(exc))], show, hide, False

    except Exception as exc:  # pylint: disable=broad-except
        logger.exception(f"[COLLAB-PAGE] Unexpected error: {exc}")
        return [], _COLLABORATION_LAYOUT, [_error_banner("An unexpected error occurred.")], show, hide, False
```

The inner `try` at `filter.py:106-112` is where the `ApiError` surfaces:

```python
        try:
            data = api_client.get_json(
                "/api/v1/graph/collaboration-network",
                params=config_to_query_params(config),
            )
        except ApiError as exc:
            translate_api_error(exc)  # raises CollaborationDataUnavailable / ValueError
            raise
```

`translate_api_error` (`src/ui/collaboration_params.py:110-129`) re-raises an
`AuthExpiredError`/`PermissionDeniedError` **unchanged** (it only maps 404 with
`detail.error == "No collaboration data"` and 400), so the re-`raise` lands in
the broad `except Exception` clause above and becomes "An unexpected error
occurred." — logged at `logger.exception` level, which is also wrong: an expired
session is not an application fault.

**(2) Ego collaboration page loader** —
`src/ui/pages/collaboration_network_ego/callbacks/filter.py`. Same structure,
**eight** outputs, in this order (`filter.py:105-112`):

```
ego-elements-store.data, ego-cytoscape.layout, ego-banner.children,
ego-banner.style, ego-empty-state.style, ego-loading-state.data,
ego-top-n-cap.options, ego-top-n-cap.value
```

Its inner `try` is at `filter.py:224-231`:

```python
        try:
            data = api_client.get_json(
                "/api/v1/graph/collaboration-network/ego",
                params=ego_query_params(config, focus_id, max_collaborators),
            )
        except ApiError as exc:
            translate_api_error(exc)  # raises CollaborationDataUnavailable / ValueError
            raise
```

and its tail (`filter.py:246-272`) mirrors the org page's three clauses, ending
in the same `except Exception` → "An unexpected error occurred.".

**(3) Explain modal** — `src/ui/components/collaboration_explain.py:595-612`,
inside `_open_explain`:

```python
        try:
            response = api_client.get_json(EXPLAIN_PATH, params=params)
        except ApiError as exc:
            try:
                translate_api_error(exc)
            except CollaborationDataUnavailable as domain_exc:
                return _error_body(str(domain_exc)), no_update
            except ValueError as domain_exc:
                return _error_body(str(domain_exc)), no_update
            except ApiError as re_raised:
                logger.error(f"[EXPLAIN] request failed: {re_raised}")
                return (
                    _error_body("Could not load the explanation. Please try again."),
                    no_update,
                )
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception(f"[EXPLAIN] unexpected error: {exc}")
            return _error_body("An unexpected error occurred."), no_update
```

The innermost `except ApiError as re_raised` catches the `AuthExpiredError` /
`PermissionDeniedError` that `translate_api_error` re-raised, and renders
"Could not load the explanation. Please try again."

### Conventions to honor

- `from common.logger import logger` — never `print()`.
- Type hints on all parameters and returns (mypy is strict; `ui.*` relaxes only
  `return-value, index, union-attr`).
- No comments that narrate *what* the code does; only *why*. Do not add a
  change-log comment.
- Destructive-action styling rules do not apply here (no destructive buttons).

## Commands you will need

Activate the virtualenv first: `source .venv/bin/activate`. `PYTHONPATH=src` is
required for anything importing app code (`pytest.ini` sets it for tests).

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (regression gate) | `pytest -m unit tests -q` | all pass |
| Just the touched suites | `pytest -m unit tests/test_collaboration_explain_ui.py tests/test_collaboration_network_page.py tests/test_ego_page_callbacks.py tests/test_ui_permission_errors.py -q` | all pass |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/ui/pages/collaboration_network/callbacks/filter.py`
- `src/ui/pages/collaboration_network_ego/callbacks/filter.py`
- `src/ui/components/collaboration_explain.py`
- `tests/test_collaboration_explain_ui.py` (add tests)
- `tests/test_ui_permission_errors.py` **or** a new
  `tests/test_collaboration_auth_routing.py` (add tests — see Test plan)
- `plans/README.md` (status row only)

**Out of scope** (do NOT touch, even though they look related):
- `src/ui/components/permission_errors.py` — the helper is correct and tested;
  do not change its contract, its message wording, or its `current_path` default.
- `src/ui/api_client.py` — the 401/403 subclassing is correct.
- `src/ui/pages/search.py`, `src/ui/pages/connectors/`, `src/ui/pages/settings/`,
  `src/ui/pages/graph/`, `src/ui/pages/catalog/` — all already use
  `handle_api_error`. Do not "align" anything else; a repo-wide sweep hides the
  real diff and is not what this plan authorises.
- The `translate_api_error` mapping in `src/ui/collaboration_params.py` — it is
  correct; 401/403 must keep falling through it unchanged.
- Any test in `tests/z_collab_validation/` — those need live Neo4j.

## Git workflow

- Branch: `advisor/018-collab-auth-error-routing` (or continue on the current
  feature branch if the operator says so).
- Commit per logical unit; message style is a plain imperative sentence, e.g.
  `Route collaboration-page auth errors to the login redirect`.
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Org page — add the auth clause first

In `src/ui/pages/collaboration_network/callbacks/filter.py`:

1. Add the import beside the existing `ui` imports (near the top; keep pylint
   import order — `from ui.api_client import ApiError` is already imported):

   ```python
   from ui.api_client import AuthExpiredError, PermissionDeniedError
   from ui.components.permission_errors import handle_api_error
   ```

   and define the page path constant at module level, beside the other
   module constants:

   ```python
   _PAGE_PATH = "/app/collaboration"
   ```

2. Insert an auth clause **immediately above** `except Exception as exc:` in
   `load_collaboration_network` (the clause order matters — Python matches the
   first compatible clause, and `AuthExpiredError`/`PermissionDeniedError` are
   `ApiError` subclasses, so they must precede the broad catch):

   ```python
       except (AuthExpiredError, PermissionDeniedError) as exc:
           logger.warning(f"[COLLAB-PAGE] Auth error: {exc}")
           return (
               [], _COLLABORATION_LAYOUT,
               [handle_api_error(exc, "load the collaboration network", current_path=_PAGE_PATH)],
               show, hide, False,
           )
   ```

   The tuple must have exactly **six** elements, matching the six `Output`s
   declared at `filter.py:66-72`, in the same order:
   `(elements, layout, banner_children, banner_style, empty_state_style, loading_state)`.
   The banner slot receives `handle_api_error`'s return. For a 403 that is a
   `dbc.Alert` (rendered in the banner region, which the `show` style makes
   visible). For a 401 it is `dash.no_update`, so the banner keeps its prior
   content and the store-driven redirect fires instead — the same behaviour the
   search page has.

   **Do not** route this through the existing `except Exception` clause by
   checking `isinstance` inside it; a dedicated clause keeps the ordering
   explicit and matches the exemplar.

3. Leave the existing `CollaborationDataUnavailable`, `ValueError` and
   `Exception` clauses unchanged, and below the new clause.

**Verify**: `python -c "import ast; ast.parse(open('src/ui/pages/collaboration_network/callbacks/filter.py').read())"` → exit 0.

### Step 2: Ego page — same change

In `src/ui/pages/collaboration_network_ego/callbacks/filter.py`:

1. Add the same two imports, and:

   ```python
   _PAGE_PATH = "/app/collaboration/person"
   ```

2. Read the `@callback([...], ...)` decorator for the ego loader on the live file
   and confirm it still declares these **eight** outputs in this order
   (`filter.py:105-112`): `ego-elements-store.data`, `ego-cytoscape.layout`,
   `ego-banner.children`, `ego-banner.style`, `ego-empty-state.style`,
   `ego-loading-state.data`, `ego-top-n-cap.options`, `ego-top-n-cap.value`.
   Then insert, above that callback's `except Exception as exc:` clause:

   ```python
       except (AuthExpiredError, PermissionDeniedError) as exc:
           logger.warning(f"[EGO-PAGE] Auth error: {exc}")
           return (
               [], _EGO_LAYOUT,
               [handle_api_error(exc, "load this person's network", current_path=_PAGE_PATH)],
               show, hide, False, cap_options, cap_update,
           )
   ```

   Adjust the trailing elements to match the decorator exactly (`cap_options` and
   `cap_update` are the final two outputs at `filter.py:243-244` today). If the
   count does not match, **STOP** — the callback has drifted and the plan's
   excerpt is stale.

**Verify**: `python -c "import ast; ast.parse(open('src/ui/pages/collaboration_network_ego/callbacks/filter.py').read())"` → exit 0.

### Step 3: Explain modal — route auth errors out of the transport handler

In `src/ui/components/collaboration_explain.py`, inside `_open_explain`
(`collaboration_explain.py:595` onwards), add an auth clause **before** the
existing `except ApiError as exc:` clause:

```python
        except (AuthExpiredError, PermissionDeniedError) as exc:
            logger.warning(f"[EXPLAIN] Auth error: {exc}")
            return _error_body(str(exc)), no_update
```

and import the two types alongside the existing `ApiError` import:

```python
from ui.api_client import ApiError, AuthExpiredError, PermissionDeniedError
```

**Why this shape, and not `handle_api_error`:** the modal is a two-output
callback (`explain-body.children`, `explain-store.data`) and the modal body is
its own feedback region. Calling `handle_api_error` here would either schedule
the redirect *and* return `no_update` for the banner slot (leaving the modal open
and blank), or render a permission alert into a slot the modal does not have. The
correct behaviour for a modal is narrower: **surface the auth failure in the
modal body and let the store-driven redirect fire for the 401 case.** For a 401,
`_error_body(str(exc))` is a momentary flash before the browser navigates to
Keycloak, which is acceptable and strictly better than an infinite "try again";
for a 403 it is a clear, accurate message.

`str(exc)` uses `ApiError.__init__`'s `message`, which for a 403/401 carries the
API's own `detail.message` (`api_client.py:76-88`) — so the user sees the
server's reason, not an invented one.

Note this clause must come before `except ApiError as exc:` — the current code
nests `translate_api_error` inside that clause, and the auth types would
otherwise be caught by it first.

**Verify**: `python -c "import ast; ast.parse(open('src/ui/components/collaboration_explain.py').read())"` → exit 0.

### Step 4: Run the gates

**Verify**:
```
pytest -m unit tests -q
```
→ all pass, no new failures. Then:
```
mypy src/ && pylint src --score=y && flake8
```
→ mypy exit 0; pylint ≥ 10.0; flake8 exit 0.

If pylint complains about the two new module-level constants being unused in one
of the files, it is because the import was added to the wrong file — re-check
which file you are in rather than adding a `# pylint: disable`.

## Test plan

Tests are `pytest` unit tests, marked `@pytest.mark.unit` (module-level
`pytestmark = pytest.mark.unit`). **A test without the marker is silently
skipped** by `pytest -m unit tests` — the CI gate — so every new test must carry
it.

### Model the structure on an existing test

`tests/test_collaboration_explain_ui.py:377-403` shows how to reach the real
server callback rather than reconstructing it:

```python
@pytest.fixture
def registered_callback():
    """The real ``collab`` explain server callback, unwrapped from Dash's context wrapper."""
    import ui.pages.collaboration_network.layout  # noqa: F401  (registers the callback)
    from dash import _callback

    for key, value in _callback.GLOBAL_CALLBACK_MAP.items():
        if (
            "collab-explain-body.children" in str(key)
            and "collab-explain-store.data" in str(key)
            and "callback" in value
        ):
            return value["callback"].__wrapped__
    raise AssertionError("collab explain server callback was not registered")
```

and the transport stub at `:395-403` monkeypatches
`explain_ui.api_client.get_json`. The existing tests
`test_callback_api_error_renders_danger_alert` (`:460`) and
`test_callback_unexpected_transport_error_renders_alert` (`:474`) are the direct
pattern to extend: drive the real callback with a stubbed transport that raises,
and assert on the returned body.

`tests/test_ui_permission_errors.py` shows how to assert a redirect was
scheduled without a browser — `_record_redirect` (`:23-31`) monkeypatches
`permission_errors.set_props` and records the store writes.

### Tests to add

Add to `tests/test_collaboration_explain_ui.py` (it already has the fixtures):

1. **`test_callback_401_renders_the_session_message_and_schedules_no_redirect_by_itself`**
   — stub `get_json` to raise `AuthExpiredError(401, message="session expired")`,
   drive `registered_callback(1, "?lookback_days=30", [_EDGE], None)`, and assert:
   - the second return value is `no_update` (the store is not written by the
     modal),
   - the body text contains `"session expired"` (the server's message is
     surfaced, not a generic string).
   This pins that the auth subclass is *not* being folded into the generic
   "Could not load the explanation" branch.

2. **`test_callback_403_renders_the_permission_message`** — as above with
   `PermissionDeniedError(403, message="Forbidden")`; assert the body contains
   `"Forbidden"` and **not** `"Please try again"` (that string is the
   pre-fix behaviour and its presence means the new clause did not run).

3. **`test_callback_generic_api_error_still_renders_the_retry_message`** —
   regression guard: a plain `ApiError(500, message="boom")` must *still* render
   "Could not load the explanation. Please try again." This proves the new clause
   narrowed rather than replaced the existing behaviour.

4. **`test_auth_error_is_logged_at_warning_not_exception`** (optional but cheap)
   — using `caplog`, assert the 401 path logs at `WARNING` and does not call
   `logger.exception`. This pins the "an expired session is not an application
   fault" intent. Skip if `caplog` proves awkward.

Add to `tests/test_ui_permission_errors.py` — **no new tests of
`handle_api_error` itself** (it is already fully covered:
`test_401_schedules_the_redirect_and_returns_no_update`, etc.). Instead, if you
prefer to test the two page loaders directly rather than via HTTP, add a new file
`tests/test_collaboration_auth_routing.py` that:

5. **`test_org_loader_routes_401_to_the_redirect_store`** — unwrap
   `load_collaboration_network` from `GLOBAL_CALLBACK_MAP` (same technique as
   `registered_callback`), stub `api_client.get_json` to raise
   `AuthExpiredError(401)`, monkeypatch `permission_errors.set_props`, call the
   loader with `search=None, pathname="/app/collaboration"`, and assert:
   - the redirect store was written with a login URL whose `next` is
     `/app/collaboration`,
   - the returned tuple has length **6** (matching the declared outputs).

6. **`test_org_loader_routes_403_to_a_permission_alert`** — same, with
   `PermissionDeniedError(403)`; assert element 3 of the tuple (the banner
   children list) contains a `dbc.Alert` whose text mentions "permission" and
   "administrator", and that the tuple length is still 6.

7. **`test_ego_loader_routes_401_to_the_redirect_store`** — the ego analogue,
   asserting the tuple length matches that callback's declared output count and
   that `next` is `/app/collaboration/person`.

If writing 5–7 requires reproducing a lot of loader setup (the ego loader has
several `State` inputs), it is acceptable to cover only the explain modal (1–3)
and the org loader (5–6), and record in `plans/README.md` that the ego loader was
verified by inspection — but say so explicitly rather than silently skipping it.

### Verification

```
pytest -m unit tests/test_collaboration_explain_ui.py tests/test_ui_permission_errors.py tests/test_collaboration_auth_routing.py -q
```
→ all pass, including the new tests. Then the full gate:
```
pytest -m unit tests -q
```
→ all pass.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `pytest -m unit tests -q` exits 0
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] Each of the three call sites has an
      `except (AuthExpiredError, PermissionDeniedError)` clause, positioned
      above its file's `except Exception` clause:
      `grep -c "except (AuthExpiredError, PermissionDeniedError)" src/ui/pages/collaboration_network/callbacks/filter.py src/ui/pages/collaboration_network_ego/callbacks/filter.py src/ui/components/collaboration_explain.py`
      → `1` for each file
- [ ] The generic "Please try again" string is now reachable only for non-auth
      errors: the test in Test plan #3 passes
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The code at the cited locations does not match the excerpts in "Current state"
  (the branch has drifted since this plan was written). In particular, if the
  org loader no longer has exactly six outputs or the ego loader no longer has
  eight, the excerpts are stale — re-derive them from the live file and report.
- `handle_api_error` no longer returns `no_update` for `AuthExpiredError`, or
  `set_auth_redirect` / the `auth-redirect` store wiring in `ui/layout.py` has
  been removed — the redirect half of this plan would then be a no-op and the
  fix would be incomplete.
- `translate_api_error` has been changed to map 401/403 to a domain error — that
  would make the new clauses unreachable and the plan's premise false.
- A test in Test plan #1–#7 fails for a reason that is not the bug being fixed —
  report the failure rather than adjusting the assertion until it passes.
- You find yourself needing to edit `permission_errors.py` or `api_client.py`.

## Maintenance notes

- **Clause order is the whole fix.** `AuthExpiredError` and
  `PermissionDeniedError` subclass `ApiError`, so any future rearrangement that
  puts a bare `except ApiError` (or `except Exception`) above the new clauses
  silently re-breaks this. A reviewer should check the ordering, not just the
  presence, of the clauses.
- **The modal deliberately diverges from the page loaders.** The pages render
  `handle_api_error`'s result into a banner region; the modal does not call
  `handle_api_error` at all and instead renders `str(exc)`. This is intentional
  (see Step 3's rationale — the modal has its own feedback region and no banner
  slot). Do not "unify" them without re-reading that rationale.
- **A 401 in the modal still relies on the store-driven redirect**, which is
  wired once in `ui/layout.py` and is app-wide. If that wiring is ever moved or
  the `auth-redirect` store is renamed, the modal's 401 path degrades to showing
  the raw message with no navigation — check `permission_errors.py:35-64` if it
  ever looks inert.
- **Related, deliberately not fixed here**: the API echoes internal exception
  text in its 400/404/500 `detail.message` for this endpoint
  (`src/api/api/graph/v1/router.py:571-608`), which is what `str(exc)` surfaces
  for non-auth errors on these paths. That is a separate, pre-existing concern
  and is out of scope — do not fold it into this plan.
- **Plan 017** (query stitching) is unrelated to this work and does not interact
  with it.
