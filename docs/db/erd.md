# Station schema

SQLite, normalised to BCNF. Every non-key column depends on the whole key of its own
table: station facts live on `station`, prices on `price_observation` (one row per station
per import batch), and where a city sits on `locality`, shared by every station in it.

```mermaid
erDiagram
    state ||--o{ place : "has"
    state ||--o{ locality : "has"
    place |o--o{ locality : "positions"
    locality ||--o{ station : "hosts"
    station ||--o{ price_observation : "priced in"
    import_batch ||--o{ price_observation : "loads"
    import_batch ||--o{ rejected_row : "rejects"

    state {
        char2 code PK
        string name UK
        char2 country "US or CA"
        char2 fips UK "null for provinces"
        bool in_scope "48 states plus DC"
    }
    place {
        string geoid PK "Census Gazetteer"
        string kind "place or cousub"
        char2 state_id FK
        string name_key "indexed with state"
        bool incorporated
        float aland_sqmi
        float lat
        float lng
    }
    locality {
        bigint id PK
        char2 state_id FK
        string name_key "unique with state"
        string place_id FK "nullable"
        string method "census_place, nominatim, ..."
        string confidence "high, medium, low, none"
        float lat
        float lng
        float uncertainty_mi
    }
    station {
        bigint id PK
        int opis_id UK
        string name
        string address
        bigint locality_id FK
        int rack_id
    }
    price_observation {
        bigint id PK
        bigint batch_id FK
        bigint station_id FK "unique with batch"
        decimal price "0 < price < 20"
        int occurrences "duplicate rows merged"
    }
    import_batch {
        bigint id PK
        string sha256 UK "re-import is a no-op"
        bool is_current "at most one, partial unique"
        int rows_total "= loaded + merged + rejected"
        string status
    }
    rejected_row {
        bigint id PK
        bigint batch_id FK
        int row_number
        string reason "e.g. outside_scope_country"
        text raw_line
    }
```

Rules the database enforces itself: the CHECK constraints on prices, coordinates and row
arithmetic, `is_current` being unique among true rows, and every foreign key using `PROTECT`
except a batch's own observations and rejects. The importer asserts the one rule SQL cannot
express here: every station has at least one observation in the current batch.
