# The Detroit Beat

An automated Michigan sports news wire with a growing original editorial desk. The public site is generated as static HTML and deployed through GitHub Pages.

## What's included

- Hourly RSS headline collection and deduplication.
- Existing ESPN-based scoreboard and Game Day sections.
- A redesigned responsive publication layout.
- An **Originals** section for staff reporting, columns, interviews and analysis.
- Individual article pages generated from Markdown.
- Author records for editorial leadership, staff writers and contributors.
- A Decap CMS newsroom at `/admin/` for editing articles and author profiles.
- Editorial workflow support for drafts, review and publishing.

## Deploy the public site

1. Push this repository to GitHub on the `main` branch.
2. In **Settings → Pages**, choose **GitHub Actions** as the deployment source.
3. Update `admin/config.yml` with the real GitHub repository (`OWNER/REPO`) and public site URL.
4. The workflow rebuilds the site hourly, on pushes to `main`, or when run manually.

## Configure the Newsroom before inviting staff

The `/admin/` interface is included, but GitHub-backed CMS login requires an OAuth provider. Do not invite staff or treat the newsroom as live until this is configured.

1. Create a GitHub OAuth App for the publication.
2. Deploy a trusted Decap CMS GitHub OAuth provider/proxy (for example, a small service on a host that supports server-side secrets).
3. Set the provider URL in `admin/config.yml` using `backend.base_url` and `backend.auth_endpoint` as required by that provider.
4. Add the OAuth app client ID to the provider's configuration. Keep the client secret in the provider host's secret/environment settings; **never commit it to this repository**.
5. Add `OWNER/REPO`, branch, and the correct public `site_url` / `display_url` to `admin/config.yml`.
6. Test sign-in, create a draft, review it, publish it, and confirm the article appears on the public site.

### Staff access note

With this GitHub-backed setup, CMS access is tied to GitHub repository access. A contributor's GitHub permissions can extend beyond article editing to repository files. Start with trusted editors only. If you later need writers to have strict content-only permissions, move the CMS content store to a role-aware service or add a dedicated editorial API before onboarding a larger staff.

## Editorial workflow

- Create authors in **Newsroom → Staff & Contributors**.
- Create stories in **Newsroom → Articles & Columns**.
- Select a team, content type and author; add a concise excerpt and article body.
- Use the CMS editorial workflow to submit drafts for review. Only published Markdown articles are rendered onto the public site.
- The starter file `content/articles/START-HERE.md` is deliberately marked as a draft and does not appear publicly.

## Local build

Install dependencies and run:

```bash
pip install -r requirements.txt
python build.py
```

The generated website is written to `docs/`. Open `docs/index.html` locally. The build fetches RSS feeds and scoreboard data, so network access is required for a fully populated local preview.

## Content and attribution

The automated news wire displays headlines, short excerpts and links to the original publishers. It does not republish full articles. Original reporting and commentary should be clearly identified and written or properly licensed by The Detroit Beat and its contributors.
