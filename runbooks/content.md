# Content jobs

Hermes starts content jobs on the box with `run_task`, using the `content-job` skill. The jobs run in the repository `FibonAdithya/content-pipeline` and open pull requests. This page lists the owner's steps. Run them after the pipeline is merged to `main` in that repository, so that jobs find the briefs.

## One-time setup

1. Give the executor's GitHub token access to `FibonAdithya/content-pipeline`.
2. Add `FibonAdithya/content-pipeline` to the `repos` list in `broker.json`. `add_repo` is not needed, because `run_task` clones from GitHub inside the container.
3. Protect the default branch of the repository if the GitHub plan allows it for private repositories. Without protection, the only guard against a push to `main` is the executor's instruction.
4. On the droplet, as the `hermes` user, pull this repository and install the skill:

   ```bash
   git -C ~/hermes-harness pull
   bash ~/hermes-harness/droplet/install-content-job.sh
   ```

5. Restart the gateway:

   ```bash
   systemctl --user restart hermes-gateway
   ```

   The restart is required for step 2. The broker runs as an MCP child process of `hermes-gateway` and reads `broker.json` once, on its first tool call (`_config()` in `broker/hermes_broker/server.py`), so a running broker does not see a new repo until the gateway restarts. Whether a new skill alone needs the restart is not verified.

## Use

1. Ask Hermes for interview questions for a post, with a skeleton or a topic. Hermes picks a slug and tells you.
2. Hermes starts the questions run (20 minutes), reports the task id and posts the questions. Answer either on the GitHub pull request, or by replying to Hermes: start each answer on a new line with its question number (`1.`), and put its source after the label `Source:`.
3. Merge the pull request and tell Hermes. Hermes starts the draft run (90 minutes). A reply you sent Hermes goes into the draft prompt unchanged, and `scripts/answers.py` in the content-pipeline repository copies each numbered answer into `interview.md`. A reply without question numbers, or one that numbers a question twice, is not used; the draft pull request lists anything that was not placed.
4. A final message that starts with `REFUSED:` is relayed as it is.

Each run needs a live grant for the box. Hermes calls `request_access` when there is none.

# LinkedIn analytics

This measures how the owner's LinkedIn posts do. Once a week the owner downloads LinkedIn's analytics export on the laptop. An hourly laptop timer loads it into the private wiki, and on Mondays Hermes sends a summary on Telegram. The design is in `docs/ai/specs/2026-12-25-linkedin-analytics-design.md`. This repository is public, so post figures, post text and names go only in the wiki.

## Each week

On LinkedIn, open the analytics page, choose the past 7 days and export. Leave the file in `~/Downloads` with the name LinkedIn gave it (`AggregateAnalytics_*.xlsx`). There is nothing else to do. The job only reads that folder.

## Files in the wiki

| File | Written by | Contents |
|---|---|---|
| `linkedin/snapshots-<year>.jsonl` | the laptop job | one line per export |
| `linkedin/performance.md` | the laptop job, on every new export | the results page |
| `linkedin/post-notes.md` | Hermes and the owner | topic, hook and posted text per post |

The droplet's wiki sync discards local edits to the first two. Posts are compared only from 7 days after posting, and a post needs 5 earlier settled posts of the same kind before it has a baseline.

## Commands on the laptop

```bash
hermes-wiki linkedin ingest --dry-run          # print the page for new exports; write nothing
hermes-wiki linkedin ingest                    # what the timer runs
hermes-wiki linkedin ingest --retry-rejected   # after a parser fix: read rejected files again
journalctl --user -u hermes-wiki-linkedin.service --since today
systemctl --user list-timers hermes-wiki-linkedin.timer
```

- A file is loaded once. The job knows it by its SHA-256, kept in `~/.local/state/hermes-wiki/linkedin-state.json` and in the snapshot files.
- When a file does not have the format we expect, the job loads nothing from it and adds one todo item that names the file and the reason. Fix `wiki/hermes_wiki/linkedin_export.py`, then run `--retry-rejected`.
- `... is not a snapshot; repair the file by hand` means a line of a snapshot file is damaged. The job writes nothing until it is fixed in the wiki repository.
- `... is too large for the contents API` means a year's snapshot file passed 1 MB. Weekly exports are small, but a 365-day export is larger, so do not load one every week.

## Rollout

The droplet comes first, so that the files are protected before they exist.

1. On the droplet, as `hermes`, pull this repository. Run Hermes's scanner on the curator prompt and on the new prompt and skill. Each must print `''`:

   ```bash
   git -C ~/hermes-harness pull
   cd ~/.hermes/hermes-agent
   for f in wiki-curator-prompt.md prompts/linkedin-weekly.md skills/linkedin-post-notes/SKILL.md; do
     venv/bin/python -c 'import sys; from tools.cronjob_tools import _scan_cron_prompt as s; print(repr(s(open(sys.argv[1]).read())))' ~/hermes-harness/droplet/$f
   done
   ```

2. Install, and update the curator's prompt:

   ```bash
   bash ~/hermes-harness/droplet/install-wiki.sh
   bash ~/hermes-harness/droplet/install-linkedin.sh
   hermes cron edit <wiki-curator job id> --prompt "$(cat ~/hermes-harness/droplet/wiki-curator-prompt.md)"
   systemctl --user start hermes-wiki-sync.service
   journalctl --user -u hermes-wiki-sync.service -n 5
   ```

   Expected: the sync prints `pushed` or `no changes`.

3. On the laptop:

   ```bash
   git -C ~/.local/share/hermes-harness-wiki pull
   ~/.local/share/hermes-harness-wiki/wiki/install-laptop.sh
   hermes-wiki linkedin ingest --dry-run
   ```

   Compare every row of the table with the spreadsheet.

4. Load the exports and turn on the timer:

   ```bash
   hermes-wiki linkedin ingest
   systemctl --user enable --now hermes-wiki-linkedin.timer
   ```

5. On the droplet, after the next sync, run the scanner on the prompt followed by the script's real output. It must print `''`:

   ```bash
   cd ~/.hermes/hermes-agent
   { cat ~/hermes-harness/droplet/prompts/linkedin-weekly.md; python3 ~/.hermes/scripts/linkedin-weekly.py; } > /tmp/linkedin-scan.txt
   venv/bin/python -c 'from tools.cronjob_tools import _scan_cron_prompt as s; print(repr(s(open("/tmp/linkedin-scan.txt").read())))'
   rm /tmp/linkedin-scan.txt
   ```

6. Create the job. Take the model, provider and delivery target from the other jobs in `hermes cron list`, and check the flags with `hermes cron create --help`:

   ```bash
   hermes cron create "30 9 * * 1" "$(cat ~/hermes-harness/droplet/prompts/linkedin-weekly.md)" --name linkedin-weekly --script linkedin-weekly.py --skill linkedin-post-notes --deliver <target> --model <model> --provider <provider>
   hermes cron run <new job id>
   ```

   Compare each figure in the message with the page, and record the cost of the run per month.

If the job is ever blocked, run step 5 first: a post's title is part of the page, and its words can set off the scanner.
