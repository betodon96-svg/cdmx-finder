"""
CDMX neighborhood quality database.

Each entry has:
  safety    0-1  physical security, perceived crime level
  lifestyle 0-1  restaurants, cafes, parks, walkable amenities, green space
  vibe      0-1  character, coolness, architectural interest, social energy

Composite is computed with weights: safety 40%, lifestyle 40%, vibe 20%
Safety is weighted as high as lifestyle because the user listed "safety included here"
under the neighborhood criterion.
"""

from __future__ import annotations
import difflib

_DB: dict[str, dict] = {
    # ── Near the office ─────────────────────────────────────────────────────
    "lomas de virreyes":        {"safety": 0.93, "lifestyle": 0.62, "vibe": 0.52},
    "lomas de chapultepec":     {"safety": 0.93, "lifestyle": 0.65, "vibe": 0.54},
    "bosque de las lomas":      {"safety": 0.94, "lifestyle": 0.56, "vibe": 0.46},
    "lomas altas":              {"safety": 0.91, "lifestyle": 0.60, "vibe": 0.50},
    "lomas reforma":            {"safety": 0.90, "lifestyle": 0.61, "vibe": 0.51},
    "lomas de bezares":         {"safety": 0.90, "lifestyle": 0.58, "vibe": 0.49},
    "molino del rey":           {"safety": 0.88, "lifestyle": 0.64, "vibe": 0.56},

    # ── Polanco / Miguel Hidalgo ─────────────────────────────────────────────
    "polanco":                  {"safety": 0.90, "lifestyle": 0.93, "vibe": 0.86},
    "polanco i sección":        {"safety": 0.90, "lifestyle": 0.91, "vibe": 0.85},
    "polanco ii sección":       {"safety": 0.90, "lifestyle": 0.91, "vibe": 0.85},
    "polanco iii sección":      {"safety": 0.90, "lifestyle": 0.92, "vibe": 0.86},
    "polanco iv sección":       {"safety": 0.90, "lifestyle": 0.92, "vibe": 0.86},
    "polanco v sección":        {"safety": 0.89, "lifestyle": 0.90, "vibe": 0.84},
    "anzures":                  {"safety": 0.86, "lifestyle": 0.81, "vibe": 0.76},
    "granada":                  {"safety": 0.83, "lifestyle": 0.78, "vibe": 0.72},
    "ampliación granada":       {"safety": 0.82, "lifestyle": 0.74, "vibe": 0.68},
    "irrigación":               {"safety": 0.84, "lifestyle": 0.68, "vibe": 0.60},
    "chapultepec morales":      {"safety": 0.87, "lifestyle": 0.80, "vibe": 0.74},

    # ── Condesa / Hipódromo ──────────────────────────────────────────────────
    "condesa":                  {"safety": 0.83, "lifestyle": 0.94, "vibe": 0.93},
    "hipódromo condesa":        {"safety": 0.83, "lifestyle": 0.93, "vibe": 0.92},
    "hipódromo":                {"safety": 0.82, "lifestyle": 0.89, "vibe": 0.88},

    # ── Roma ────────────────────────────────────────────────────────────────
    "roma norte":               {"safety": 0.81, "lifestyle": 0.93, "vibe": 0.94},
    "roma sur":                 {"safety": 0.79, "lifestyle": 0.84, "vibe": 0.84},

    # ── Juárez / Cuauhtémoc ──────────────────────────────────────────────────
    "juárez":                   {"safety": 0.76, "lifestyle": 0.86, "vibe": 0.88},
    "cuauhtémoc":               {"safety": 0.73, "lifestyle": 0.79, "vibe": 0.80},
    "san rafael":               {"safety": 0.71, "lifestyle": 0.73, "vibe": 0.74},
    "santa maría la ribera":    {"safety": 0.72, "lifestyle": 0.76, "vibe": 0.79},

    # ── Escandón / Tacubaya ──────────────────────────────────────────────────
    "escandón":                 {"safety": 0.78, "lifestyle": 0.76, "vibe": 0.73},
    "escandón i sección":       {"safety": 0.78, "lifestyle": 0.76, "vibe": 0.73},
    "escandón ii sección":      {"safety": 0.77, "lifestyle": 0.73, "vibe": 0.71},
    "tacubaya":                 {"safety": 0.67, "lifestyle": 0.61, "vibe": 0.59},

    # ── Del Valle / Narvarte ─────────────────────────────────────────────────
    "del valle":                {"safety": 0.80, "lifestyle": 0.73, "vibe": 0.66},
    "del valle norte":          {"safety": 0.80, "lifestyle": 0.73, "vibe": 0.66},
    "del valle centro":         {"safety": 0.79, "lifestyle": 0.72, "vibe": 0.65},
    "del valle sur":            {"safety": 0.79, "lifestyle": 0.70, "vibe": 0.63},
    "narvarte poniente":        {"safety": 0.79, "lifestyle": 0.71, "vibe": 0.66},
    "narvarte oriente":         {"safety": 0.78, "lifestyle": 0.69, "vibe": 0.63},
    "insurgentes mixcoac":      {"safety": 0.79, "lifestyle": 0.68, "vibe": 0.62},
    "álamos":                   {"safety": 0.76, "lifestyle": 0.65, "vibe": 0.60},

    # ── Santa Fe / West ──────────────────────────────────────────────────────
    "santa fe":                 {"safety": 0.82, "lifestyle": 0.63, "vibe": 0.45},
    "contadero":                {"safety": 0.80, "lifestyle": 0.55, "vibe": 0.46},
    "cuajimalpa":               {"safety": 0.75, "lifestyle": 0.56, "vibe": 0.47},
    "zedec santa fe":           {"safety": 0.83, "lifestyle": 0.64, "vibe": 0.46},

    # ── Centro ───────────────────────────────────────────────────────────────
    "centro histórico":         {"safety": 0.62, "lifestyle": 0.80, "vibe": 0.83},
    "doctores":                 {"safety": 0.60, "lifestyle": 0.61, "vibe": 0.62},
    "tepito":                   {"safety": 0.22, "lifestyle": 0.36, "vibe": 0.40},
    "guerrero":                 {"safety": 0.38, "lifestyle": 0.45, "vibe": 0.50},
    "lagunilla":                {"safety": 0.44, "lifestyle": 0.51, "vibe": 0.54},

    # ── Other Cuauhtémoc ─────────────────────────────────────────────────────
    "buenavista":               {"safety": 0.68, "lifestyle": 0.65, "vibe": 0.62},
    "tabacalera":               {"safety": 0.68, "lifestyle": 0.68, "vibe": 0.70},
    "atlampa":                  {"safety": 0.65, "lifestyle": 0.60, "vibe": 0.63},

    # ── Benito Juárez ────────────────────────────────────────────────────────
    "portales norte":           {"safety": 0.77, "lifestyle": 0.66, "vibe": 0.60},
    "portales":                 {"safety": 0.77, "lifestyle": 0.66, "vibe": 0.60},
    "ciudad de los deportes":   {"safety": 0.79, "lifestyle": 0.68, "vibe": 0.62},
    "san pedro de los pinos":   {"safety": 0.78, "lifestyle": 0.67, "vibe": 0.61},
    "xoco":                     {"safety": 0.78, "lifestyle": 0.69, "vibe": 0.64},

    # ── Coyoacán ─────────────────────────────────────────────────────────────
    "coyoacán":                 {"safety": 0.81, "lifestyle": 0.80, "vibe": 0.80},
    "del carmen":               {"safety": 0.81, "lifestyle": 0.79, "vibe": 0.79},
    "jardines del pedregal":    {"safety": 0.85, "lifestyle": 0.66, "vibe": 0.60},

    # ── Interlomas / Huixquilucan ────────────────────────────────────────────
    "interlomas":               {"safety": 0.87, "lifestyle": 0.66, "vibe": 0.52},
    "huixquilucan":             {"safety": 0.85, "lifestyle": 0.63, "vibe": 0.50},
}

_DEFAULT = {"safety": 0.70, "lifestyle": 0.60, "vibe": 0.55}


def _composite(d: dict) -> float:
    return d["safety"] * 0.40 + d["lifestyle"] * 0.40 + d["vibe"] * 0.20


def get_neighborhood_data(colonia: str, delegacion: str = "") -> dict:
    key = colonia.lower().strip()

    # Exact match
    if key in _DB:
        data = dict(_DB[key])
        data["composite"] = _composite(data)
        data["matched"] = colonia
        return data

    # Substring match (handles "Polanco IV Sección" → "polanco iv sección")
    for db_key, val in _DB.items():
        if db_key in key or key in db_key:
            data = dict(val)
            data["composite"] = _composite(data)
            data["matched"] = db_key
            return data

    # Fuzzy match — handles typos from scraping
    close = difflib.get_close_matches(key, _DB.keys(), n=1, cutoff=0.72)
    if close:
        data = dict(_DB[close[0]])
        data["composite"] = _composite(data)
        data["matched"] = close[0]
        return data

    # Unknown neighborhood: conservative defaults with slight uncertainty penalty
    data = dict(_DEFAULT)
    data["composite"] = _composite(data) * 0.92  # uncertainty haircut
    data["matched"] = "unknown"
    return data
