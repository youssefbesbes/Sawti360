"""
Pure business rules, ported from web/src/core and web/src/state (the browser keeps its own copy).
Everything that is hashed or signed here must give the exact bytes the browser computes:
canonical_json() follows JSON.stringify, dates follow Date.toISOString().
"""
