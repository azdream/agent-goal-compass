<p align="right"><b>English</b> · <a href="README.ko.md">한국어</a> · <a href="README.ja.md">日本語</a></p>

<picture><source media="(prefers-color-scheme: dark)" srcset="assets/en/hero-dark.webp"><img src="assets/en/hero.webp" width="100%" alt="A dithered sunset sky and a compass pointing north. Stay on course. Ship what you set out to."></picture>

# Compass

**Stay on course. Ship what you set out to.** Compass is a Claude Code plugin that keeps your original goal in view and checks whether each new request still heads toward it.

[Install](#install) · [Usage](#usage) · [Choose a judge](#choose-a-judge) · [What leaves your machine](#what-leaves-your-machine) · [Accuracy and limits](#accuracy-and-limits)

## Why it exists

I once kept adding features to a project, one at a time, and **ended up with a completely different product.**

Each request sounded reasonable. "This would be nice to have." "While we're at it, that too." The AI built whatever I asked for, quickly, and drifted off course just as quickly. There was plenty of rowing power, but nobody was watching where the boat was going.

So I put a compass on it.

1. **Set a goal.** Write it in one sentence before you start.
2. **Check your direction.** Run `/compass:check` before a task, or turn on automatic checking to check every request.
3. **Hear about it when you drift.** Compass stops and says why. You decide whether to continue or change the goal.

## What it looks like

Here the goal is "Build onboarding for our to-do app that gets new users to a first result within 10 minutes".

**"Add a sample data button to the empty list screen so new users can see their first result right away"**

<picture><source media="(prefers-color-scheme: dark)" srcset="assets/en/pass-dark.svg"><img src="assets/en/pass.svg" alt="On course"></picture>

**"Add retry logic to the refund API"**

<picture><source media="(prefers-color-scheme: dark)" srcset="assets/en/drift-dark.svg"><img src="assets/en/drift.svg" alt="Off course"></picture>

> This project is **experimental**, and verdicts can be wrong. Read [Accuracy and limits](#accuracy-and-limits) first.

## What leaves your machine

- **Without a key**, Claude is the judge and nothing is sent to TypeSafe.
- **With a key**, each check sends your goal, the full request and work context to `api.typesafe.ai`. Context means the previous requests, a digest of `script.md`, and the last work summary if you turned that on.
- By default, Compass checks only when you run `/compass:check`. Automatic checking is off.
- Secrets in known formats are masked as `***`, but masking isn't perfect. Don't check requests that contain sensitive information.
- Your goal and history are stored locally, per session, in the project's `.compass/` folder.

## Install

**You need:** Claude Code 2.1.275 or later and Python 3. If you use a Jev key, you also need `curl`. Tested on macOS.

### 1. Install the plugin

Paste this into Claude Code. You don't need a key.

```
/plugin install compass --marketplace azdream/agent-goal-compass
```

If the `/compass:` commands don't appear, run `/reload-plugins`.

### 2. Set a goal

In the project you're working on, run this with your own goal in place of the example. Each session keeps its own goal, which also applies in subfolders. Run the command again to change it. A new session starts without a goal, and so does `/clear`. To carry on with an earlier one, tell Claude "Continue my previous Compass goal".

**Name what you're building.** A goal that says "onboarding for our to-do app" can filter out unrelated requests better than one that only says "onboarding" ([why](#accuracy-and-limits)).

```
/compass:goal Build onboarding for our to-do app that gets new users to a first result within 10 minutes
```

If Claude Code asks for permission, check that the command is `python3`, then allow it.

### 3. Try it

Check a request that has nothing to do with your goal.

```
/compass:check Find a good restaurant for this weekend
```

If you see **Off course** or **Check course**, Compass is working: either way, it stopped the request. Which one you get depends on the judge and your goal. From now on, run `/compass:check <task>` before you start a task.

### Turn settings on or off

Both of these are off when you install.

| Setting | When on |
|---|---|
| `auto_check` | Checks every request automatically ([details](#automatic-checking)) |
| `work_summary` | Summarizes each finished task and uses it in the next check ([details](#work-summaries)) |

To change them, run:

```
/plugin configure compass@compass
```

## Choose a judge

Compass works without a key. Jev judges if you have a key; otherwise Claude Haiku does.

| | Claude (default) | Jev |
|---|---|---|
| Setup | None | Get a key and add it |
| Time per check | About 6 seconds (Haiku) | About 0.3 seconds |
| Cost | Your Claude usage (about 3,700 tokens with Haiku) | TypeSafe pricing |
| Shows | Verdict and reason | Verdict, reason and scores |

To use a stronger model, tell Claude "Change the Compass judge model to sonnet". You can use a name such as `haiku`, `sonnet` or `opus`, or a full model ID, for all projects or just one. An environment variable works too.

```bash
export COMPASS_CLAUDE_MODEL=sonnet
```

To use Claude even when you have a key, set `COMPASS_JUDGE=claude`. Detailed settings and comparison results are in [judge.md](skills/compass/references/judge.md) (Korean).

## Add a Jev key (optional)

No key is included. To use Jev, get your own.

1. Create a key in the [TypeSafe console](https://console.typesafe.ai/keys). TypeSafe's pricing applies.
2. Save it to a file from your terminal. Don't paste the key into a Claude chat.

```bash
mkdir -p ~/.config/compass && (umask 077; read -rs KEY; printf '%s\n' "$KEY" > ~/.config/compass/key)
```

After running this, paste the key and press Enter. Nothing appears on screen.

3. Run `/compass:status` in Claude Code. The key is saved if `Key` says `present` and `Judge` says `Jev`. To confirm that the key works, tell Claude "Check my Compass key".

To go back to Claude, delete `~/.config/compass/key`. If you registered a key with 0.6 or earlier, delete `~/.config/estc/key` too. You can also supply a key through `JEV_API_KEY`, `COMPASS_KEY_FILE` or a `.env.jev` file in the project.

## Usage

| Command | What it does |
|---|---|
| `/compass:goal <goal>` | Sets your goal and makes a compass card |
| `/compass:check <task>` | Checks whether a task fits your goal |
| `/compass:status` | Shows your goal and current state |

| Result | Meaning |
|---|---|
| ✅ On course | Work continues |
| ❓ Check course | The request is hard to interpret or widens the scope, so Compass asks |
| 🚨 Off course | Work stops and you see why |
| ⚠ Compass inactive | The check couldn't run, for example because of an API error |

### Compass cards

| Light | Dark |
|---|---|
| ![Goal card](assets/en/goal.svg) | ![Goal card](assets/en/goal-dark.svg) |

- **The needle is your direction.** It settles on north when you're on course and swings away when you aren't. With Claude as the judge, it points 50° off for Check course and 150° off for Off course. With Jev, the angle follows the direction score, and the direction and fit scores appear as text.
- Where Claude can draw, such as the Claude desktop app, cards appear in the conversation, including when automatic checking stops a request. In a terminal you get text instead. To change your goal from the card, edit the text and select **Change goal**. That fills in the command, and nothing changes until you send it.

### Language

Cards and messages appear in Korean, English or Japanese, following **the language of your goal**. To fix one language, tell Claude "Set the Compass language to English" or use an environment variable.

```bash
export COMPASS_LANG=en
```

The values are `ko`, `en` and `ja`. Detailed output from `config`, `label` and `source`, and messages about invalid setting values, are still in Korean only.

### Work summaries

When a task ends, Claude Haiku writes a few lines in the background about what was done, and the next check takes them into account. This helps Compass recognize follow-up work when a request names a file or screen that the goal alone doesn't explain. Requests with no clear target, such as "keep going with that", still get a question. Each request is still judged once, so you don't wait longer.

- **Off by default.** Turn on `work_summary` in the [plugin settings](#turn-settings-on-or-off). Each finished task uses a little of your Claude usage.
- Haiku reads the last request and reply plus the beginning of your README and planning documents. The result is saved per session in `.compass/`, and `/compass:status` shows it.
- A request sent right after a task ends may not have the summary yet. Runs that exit as soon as they answer, such as `claude -p`, don't produce one.
- Effect: we took 3 requests that used internal names and made sense only with context, and had Claude Haiku judge each 5 times. Passes rose from 9 of 15 to 14 of 15. Unrelated requests still failed all 25 times with a summary attached. This is a small sample we made ourselves, in Korean.

### Automatic checking

With `auto_check` on in the [plugin settings](#turn-settings-on-or-off), Compass checks every request in sessions that have a goal. It doesn't judge the first request of a new session by an old goal. Instead it suggests a new goal and, if there is a previous one, asks once whether to continue it. A session without a goal isn't checked, and neither are runs with nobody to answer, such as `claude -p`. It doesn't stop comments or questions just for being unclear. When the Jev scores meet the thresholds, an unclear task also goes ahead if the conversation makes it clear. With Claude as the judge, each request waits a few seconds, and longer with stronger models. Commits, pushes, PR/MR work, and branch or worktree cleanup in the current workspace are skipped, as are terminal commands you run yourself. Changes across several projects need a goal even if they're only Git work. The environment variable `COMPASS_HOOK=on|off` overrides the setting.

In a subfolder, Compass uses this session's goal from the nearest parent folder that has one. Running `/compass:goal` there sets a goal for that subfolder only and leaves the parent's goal alone. A goal set in your home folder doesn't apply to the folders below it.

## Accuracy and limits

- **All of these figures come from small Korean samples we made ourselves.** They don't generalize, and accuracy in English and Japanese hasn't been measured.
- After we set the thresholds, Jev got 11 of 14 new requests right and wrongly stopped 3 of 7 valid ones. The later setup, which includes work context, got 30 of 31 right. In a separate comparison with Jev on 23 requests, Claude Haiku got 20 to 22 right. Stronger models haven't been measured.
- The judging criteria sent to the model are in Korean, whatever language you use.
- In projects without work context, Compass may question valid requests.
- **A goal that doesn't name the product can let unrelated requests through.** With Jev and no work context, the goal "Build onboarding that gets new users to a first result within 10 minutes" passed 4 of 18 unrelated requests, all of them about sorting vacation photos. Adding "for our to-do app" brought that to 0 of 18. We tested this on one goal only, in English, Korean and Japanese.
- **This isn't a security control.** Instructions inside a request can change the verdict. Approve risky actions separately.

## Development

```bash
python3 -m unittest discover -s tests
```

```bash
claude plugin validate --strict .
```

Tests use no network and no key. To rebuild the images on this page, run `python3 tools/build_images.py` (needs macOS, Chrome and `cwebp`). This project isn't affiliated with TypeSafe or Anthropic.

## Support

If Compass kept you on course, you can support its development through [Buy Me a Coffee](https://buymeacoffee.com/ethices) or [PayPal](https://paypal.me/ethices). ☕

## License

Released under the [MIT License](LICENSE). You can use, modify and distribute it freely, including commercially. When you distribute it, include the copyright notice and license text. It's provided as is, without warranty.
