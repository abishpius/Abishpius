# Abish Pius - Personal Website

[Access Here](https://abishpius.github.io/Abishpius/)

## About Me

Data Scientist and AI/ML Engineer working on generative AI, agentic systems, computer vision and cloud machine learning. Currently an AI/ML Engineer at Kloudstax, delivering solutions with Google's Agent Development Kit (ADK) and consulting on AI implementations.

### Professional Summary

- **Current Role**: AI/ML Engineer at Kloudstax (Jun 2025 – Present)
- **Previous Roles**: Data Scientist at United States Steel Corporation (Jan 2021 – Jun 2025), Freelance Big Data Solutions Expert on Upwork (Oct 2021 – Mar 2023)
- **Education**:
  - MS in Computational Biomedicine, University of Pittsburgh (2019-2020)
  - BS in Neuroscience, University of Pittsburgh (2013-2017)

### Key Achievements

- 🏆 **2025 MLB Hackathon Winner** - Won $5000 prize with TensorFlow SpatioTemporal Neural Network model
- 🎯 **Top 3% in March Machine Learning Mania 2026** - 92nd of 3,462 teams
- 🤖 **15+ agentic solutions delivered** with Google ADK
- 💰 **Over $750,000 secured** in committed spend and project SOWs
- 📈 **>10% expected returns** compared to baseline from an iron ore price forecasting and hedging strategy
- 🎯 **98% precision** in automated pipe inventory counting using computer vision

### Technical Skills

**AI/ML & Agents**: ADK, CrewAI, LangChain, Prompt Engineering, PyTorch, TensorFlow, OpenCV
**Cloud & Data**: GCP, AWS, Azure, Spark, SQL, Kedro
**Languages & Tools**: Python, R, Bash, Docker, Git
**Certifications**: AWS Certified Machine Learning - Specialty (Feb 2026 – Feb 2029), Google Professional Machine Learning Engineer (Apr 2024 – May 2028)

### Publications & Content

- 📚 **The Professional's Introduction to Data Science with Python**
  - [Book Website](https://abishpius.github.io/data-science-book/)
  - Purchase: [Kindle ($1.99)](https://kdp.amazon.com/amazon-dp-action/us/dualbookshelf.marketplacelink/B0G39M1KQM) | [Hardcover ($49.99)](https://kdp.amazon.com/amazon-dp-action/us/dualbookshelf.marketplacelink/B0G3HV8TBL)
- 📚 [R Tutorial From Scratch](https://github.com/abishpius/R-Tutorial-From-Scratch/wiki) - Complete guide to R programming
- 📝 [Medium Blog](https://abishpius.medium.com/) - AI/ML insights and data science articles

---

## Website Architecture

This personal website is a responsive static site showcasing my professional background, projects, and publications.

### Tech Stack

- **Frontend**: HTML5, CSS3, JavaScript (Vanilla)
- **Styling**: Custom CSS with CSS Grid and Flexbox
- **Icons**: Font Awesome 6.4.0
- **Design**: Mobile-first responsive design
- **Color Scheme**: Purple (#6f42c1) and Gold (#ffc107) - my high school alma mater colors

### Features

- 🎨 **Modern Design**: Clean, professional layout with smooth animations
- 📱 **Fully Responsive**: Optimized for desktop, tablet, and mobile devices
- 🎯 **Interactive Navigation**: Smooth scrolling with active section highlighting
- ✨ **Animations**: Intersection Observer API for scroll-triggered animations
- 📧 **Contact Form**: Functional contact form with mailto integration
- 📝 **Native Blog**: Searchable archive, RSS feed and article pages generated from Markdown
- 🎭 **Easter Egg**: Secret code activation for rainbow animation

---

## Automated Blog

On Monday, Wednesday and Friday at 7:00 PM Eastern, a scheduled task on my Windows laptop researches recent AI and data science developments, writes an article, reviews it and publishes it to [the blog](https://abishpius.github.io/Abishpius/blog/). If nothing meets the quality bar, or the laptop is off, nothing is published that evening.

It uses the installed Claude Code program with its normal subscription sign-in. There are no API keys, search services or servers to pay for. GitHub only tests and deploys what is pushed.

### Setup

Needs Windows, Python 3.12 or later, Git signed in to GitHub, and Claude Code signed in with a subscription. In PowerShell:

```powershell
.\scripts\setup.ps1              # private clone, Python packages, sign-in checks
.\scripts\run-blog.ps1 -DryRun   # write a draft and preview it locally
.\scripts\install-schedule.ps1   # turn on the schedule
.\scripts\status.ps1
```

Two account settings cannot be changed by the scripts:

1. **GitHub > Settings > Pages > Source**: choose **GitHub Actions**. With "Deploy from a branch", every push is deployed twice and the older method can finish last.
2. **[Claude usage settings](https://claude.ai/settings/usage)**: keep usage credits (extra usage) **off**. Every run checks this and generates nothing if it is on.

### Commands

| Script | Purpose |
|---|---|
| `setup.ps1` | Prepare or repair the installation. Run it again when Python packages change |
| `run-blog.ps1 -ResearchOnly` | Rank today's topics |
| `run-blog.ps1 -DryRun` | Write a reviewed draft with a local preview |
| `run-blog.ps1 -Publish` | Write and publish now, at any time of day. Still at most one article a day |
| `run-blog.ps1 -DryRun -Topic "..."` | Use your own subject or URL. Skips the topic score, not the review |
| `status.ps1` | Next run, last results, last failure, and whether Claude Code and Git are ready |
| `pause-schedule.ps1`, `resume-schedule.ps1` | Turn scheduled runs off and on |
| `install-schedule.ps1`, `uninstall-schedule.ps1` | Create or replace the task, or remove it |
| `test-blog.ps1` | Run all tests. Makes no AI calls |

### Architecture

```mermaid
flowchart TD
    T[Task Scheduler] --> P[Sync the private clone]
    P --> A[Collect from ~50 sources] --> B[Remove topics already covered]
    B --> C[Shortlist 30 and read their pages]
    C --> D[Claude Code: score and plan] --> E[Python fetches the evidence]
    E --> W[Claude Code: write] --> K[Automatic checks]
    K --> R[Claude Code: independent review]
    R -- "up to 2 revisions" --> W
    R --> V[Validate, build, run tests] --> M[Commit and push]
    M --> G[GitHub Actions: test and deploy] --> Z[Check the live article]
```

| Path | Purpose |
|---|---|
| `content/posts/` | Articles as Markdown with YAML front matter. This is the source of truth |
| `blog/`, `assets/blog/covers/`, `rss.xml`, `sitemap.xml`, `robots.txt` | Generated. Do not edit by hand |
| `index.html` | Normal page. Only the part between the `BLOG:START` and `BLOG:END` comments is generated |
| `templates/`, `assets/blog/blog.css`, `assets/blog/blog.js` | Blog design |
| `automation/config/` | Settings, models, limits and sources |
| `automation/prompts/` | Instructions for each step |
| `data/article_history.json` | Everything ever published, used to prevent repeats |
| `scripts/` | The commands above |
| `tests/` | Run before every publication and deployment |

Everything else stays on the laptop, in `%LOCALAPPDATA%\AbishPiusBlog`:

| Item | Content |
|---|---|
| `repo`, `venv` | Private clone and Python environment. Do not work in this clone: runs stop if they find changes they did not make |
| `drafts` | The latest run: `summary.md`, `draft.md` and `preview` |
| `logs`, `failures` | Daily logs, and a report for each run without an article. Kept for 90 days |
| `state.json`, `config.json`, `usage.json` | Last results, program paths, and AI calls by month |

### How it works

**Schedule.** The task starts at 7:00, 7:30 and 8:00 PM. Once an article is published or a run reaches a final decision, the later starts do nothing. They only help after temporary problems, such as no network or a usage limit. Runs outside 7–10 PM Eastern publish nothing. The task runs only while you are signed in (a locked screen is fine), does not wake the laptop, does not catch up on missed evenings, and stores no password.

**Selection.** Code shortlists candidates by source credibility, recency, coverage and relevance. Claude then scores significance (20), usefulness (20), relevance (15), novelty (15) and audience interest (10). Code adds credibility (10) and recency (10). Topics need 75. The editorial calendar only affects the order of topics that qualify. If none qualify, the window widens from 7 to 14 days.

**Evidence.** Claude names the pages and arXiv searches it needs, and Python fetches them. Articles may cite only pages that were read in that run, with at least two credible sources including a primary one.

**No repeats.** A topic is rejected if its URL, paper or product version was covered before, or if it closely resembles an article from the last 30 days.

**Checks and review.** Code checks that:

- key claims carry quotations that really appear in the source
- links, citations, length, code syntax and banned phrases are in order
- there are no first-person experience claims

A separate call then reviews the article. Publishing needs 85 overall, 85 for accuracy, no unsupported claims and no material issues. After two failed revisions the article is dropped. These checks reduce errors but cannot rule them out, so read new articles when you can.

**Code examples** run in an isolated container if Docker is running and the image exists (`docker build -t blog-sandbox automation/sandbox`). Without Docker they are labelled "Syntax checked, not executed".

**Isolation.** Claude Code runs in an empty folder with no tools, project files, hooks, plugins or MCP servers. It does not receive API keys or Git credentials, and returns only structured text. Web content is treated as untrusted, HTML is sanitized, and requests to private network addresses are blocked. Publishing happens after all AI calls, commits only article files, and never forces a push.

**Recovery.** If a push fails, the approved article is kept and tried again the same evening. If the push works but the website is slow, the next run checks again instead of writing a second article. Leftovers of an interrupted run are cleaned up automatically.

### Usage and cost

There is no separate bill. A normal run makes 4 to 8 calls that count against the same Claude plan limits as your own use, so a run can fail if the limit is used up, and a run leaves you less for the evening. Limits per run are under `plan_limits` in `settings.yaml`.

Anthropic can change how plans cover non-interactive use. Each run confirms the subscription sign-in and that extra usage billing is off, and stops otherwise.

Paid API providers remain available but are never used automatically. To use one, set `BLOG_AI_PROVIDER` to `anthropic` or `gemini` and provide that provider's key as an environment variable. Spending is then limited by `budget` in `settings.yaml`.

### Everyday changes

**Correct an article.** Edit its file in `content/posts/`, add `updated: "YYYY-MM-DD"` to the front matter, run `python -m automation.build_site`, then commit and push everything.

**Remove an article.** Set `status: withdrawn` in its front matter, rebuild, commit and push. Its history entry stays, so the topic is not written again.

**Change the schedule.** Edit the days and times in `scripts/install-schedule.ps1` and `publishing` in `settings.yaml`, push, and run `setup.ps1` and `install-schedule.ps1` again.

**Change the writing style.** Edit `automation/prompts/writer.md`. Lengths and quality thresholds are in `settings.yaml`, and banned phrases are in `automation/validation.py`.

**Change sources.** Edit `automation/config/sources.yaml`. Set `enabled: false` to pause a source. Add its domain to `primary_domains` or `credible_domains` if it may count as evidence.

Changes take effect once they are pushed to `master`, because runs use the private clone.

**Maintenance on GitHub.** Actions > Blog maintenance can redeploy the website or check that the sources of published articles still work.

### Troubleshooting

Start with `status.ps1`, then the newest file in `failures` or `logs`.

| Message | What to do |
|---|---|
| `Claude Code is not signed in` or `sign-in is missing or expired` | Run `claude` in a terminal and sign in with your subscription |
| `Claude usage limit reached` | Nothing. The next start or the next scheduled day tries again |
| `Extra usage billing is turned on` | Turn usage credits off in the Claude usage settings |
| `no topic reached the minimum quality score` | Expected on quiet days |
| `did not pass checks and review` | Read the review notes in the report before lowering thresholds |
| `unexpected changes` or `local commits that were not pushed` | Something was edited in the private clone. Move it elsewhere |
| `Python packages are out of date` | Run `setup.ps1` |
| `push failed` | Run `git push` in any clone to renew the GitHub sign-in |
| `not online yet` | Look at the repository's Actions page. The article is not written twice |

### Good to know

- Search engines read `robots.txt` only from the root of a domain, so the copy under `/Abishpius/` has no effect there. Submit `https://abishpius.github.io/Abishpius/sitemap.xml` in Google Search Console instead.

_Last updated: January 2027_
