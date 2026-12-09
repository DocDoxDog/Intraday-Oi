# Migration sequence

These migration files are immutable once applied to a Supabase project.

The historical sequence contains a duplicate `011_` prefix:
- `011_gamma_table_full.sql`
- `011_news_announcements.sql`

Do not rename or reorder those files. Renaming an applied migration can
desynchronize the repository from Supabase migration history.

The numbered sequence currently reaches `013_`; later migrations use
timestamp-based names. If a new numbered migration is required, start at
`019_` or higher and continue sequentially. Do not reuse an existing prefix.

Before changing an applied migration, verify migration history with the
Supabase CLI and treat the existing database state as authoritative.
