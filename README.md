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
**Certifications**: AWS Certified Machine Learning - Specialty (Feb 2026 – Feb 2029), Google Professional Machine Learning Engineer (Apr 2024 – Apr 2026)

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

Three times a week (Monday, Wednesday and Friday at 7:00 PM Eastern) GitHub Actions researches recent AI and data science developments, writes an article, reviews it and publishes it to [the blog](https://abishpius.github.io/Abishpius/blog/). If nothing meets the quality bar, it publishes nothing and explains why in the run summary.

### One-time setup

1. **Settings > Pages > Build and deployment > Source**: choose **GitHub Actions**. Deployment also worked with the older "Deploy from a branch" setting when this was set up, but then every push is deployed twice, and the branch build can finish last and replace the workflow's version.
2. **Settings > Secrets and variables > Actions > Secrets > New repository secret**: add `ANTHROPIC_API_KEY` (or `GEMINI_API_KEY`, see [Change AI provider](#change-ai-provider)). Only the key for the selected provider is needed. Web search uses the same key. Also set a monthly spending limit in the provider's console, as a backstop that does not depend on this code.
3. Try it: **Actions > Research and publish blog > Run workflow > Draft without publishing**. Read the summary and download the `blog-run` artifact to see the preview.

Workflow permissions are declared in the workflow files, so the repository default can stay read-only. If an organization policy blocks write access for workflows, allow it under Settings > Actions > General. If you add branch protection to `master`, let GitHub Actions bypass it; otherwise the publish step fails and the live site stays as it was.

### Architecture

```mermaid
flowchart TD
    T[Schedule or manual run] --> G
    subgraph G["generate job: read-only, holds the AI key"]
      A[Collect from ~50 sources] --> B[Remove topics already covered]
      B --> C[Score out of 100] --> D[Read the top 3 in depth]
      D --> E[Gather evidence by web search] --> W[Write]
      W --> K[Automatic checks and code sandbox]
      K --> R[Independent review]
      R -- "up to 2 revisions" --> W
    end
    G -- article bundle --> P
    subgraph P["publish job: can write, no AI key"]
      V[Validate again] --> S[Build site] --> Q[Run tests] --> M[Commit and push]
    end
    P --> L[deploy job: GitHub Pages] --> Z[Verify the live site]
```

| Path | Purpose |
|---|---|
| `content/posts/` | Articles as Markdown with YAML front matter. This is the source of truth |
| `blog/`, `assets/blog/covers/`, `rss.xml`, `sitemap.xml`, `robots.txt` | Generated. Do not edit by hand |
| `index.html` | Normal page. Only the part between the `BLOG:START` and `BLOG:END` comments is generated |
| `templates/`, `assets/blog/blog.css`, `assets/blog/blog.js` | Blog design |
| `automation/config/` | Settings, models, budget and sources |
| `automation/prompts/` | Instructions for each AI role |
| `data/article_history.json` | Everything ever published, used to prevent repeats |
| `data/usage.json` | Estimated spending by month |
| `tests/` | Run before every publication and deployment |

### How it works

**Research.** Sources in `sources.yaml` are RSS feeds, GitHub releases, arXiv, official pages and community sites. Community sites only help find topics. A source that fails is skipped and listed in the summary.

**Selection.** An inexpensive model scores significance (20), usefulness (20), relevance (15), novelty (15) and audience interest (10). Code adds source credibility (10) and recency (10). Topics need 75. The editorial calendar and category balance only affect the order of topics that qualify. If none qualify, the window widens from 7 to 14 days.

**No repeats.** A topic is rejected if its URL, paper or product version was covered before, or if it closely resembles an article from the last 30 days. Re-running a workflow cannot publish twice.

**Writing and review.** Articles may cite only pages that were actually fetched in that run, with at least two credible sources including a primary one. Code then checks that:

- key claims carry quotations that really appear in the source
- links, citations, length, code syntax and banned phrases are in order
- there are no first-person experience claims
- self-contained Python examples run in a container with no network or credentials, and the output shown is real

A separate review call scores the article. Publishing needs 85 overall, 85 for accuracy, no unsupported claims and no material issues. After two failed revisions the article is dropped.

These checks reduce errors but cannot rule them out. The writer and reviewer are both AI models, so read new articles when you can.

**Security.** Web content is treated as untrusted. The models have no tools except the provider's web search, and return only structured text. The job that talks to them cannot write to the repository, and the job that writes has no AI key and commits only approved paths. HTML is sanitized, and requests to private network addresses are blocked.

### Everyday tasks

**Publish now.** Actions > Research and publish blog > Run workflow:

| Mode | Result |
|---|---|
| Full research and publication | Same as a scheduled run |
| Research only | Ranked topics in the summary |
| Draft without publishing | Reviewed draft and preview in the `blog-run` artifact |
| Publish a specific topic | Enter a subject or a URL. Skips ranking, but not review |
| Rebuild the website | Redeploys the site |
| Revalidate existing articles | Runs the tests and checks that source links still work |

**Pause.** Settings > Secrets and variables > Actions > **Variables**: create `BLOG_AUTOMATION` with the value `off`. Manual runs still work. Delete it to resume. To stop everything, use Actions > Research and publish blog > ... > Disable workflow.

**Correct an article.** Edit its file in `content/posts/`, add `updated: "YYYY-MM-DD"` to the front matter, run `python -m automation.build_site`, then commit and push everything.

**Remove an article.** Set `status: withdrawn` in its front matter, rebuild, commit and push. Its history entry stays, so the topic is not written again.

**Change the schedule.** Edit `cron` in `.github/workflows/publish-blog.yml`, and the matching check in `tests/test_site.py`. The `timezone` line handles daylight saving time. GitHub can start scheduled runs late when it is busy.

**Change the writing style.** Edit `automation/prompts/writer.md`. Lengths and quality thresholds are in `settings.yaml`, and banned phrases are in `automation/validation.py`.

**Change sources.** Edit `automation/config/sources.yaml`. Set `enabled: false` to pause a source. Add its domain to `primary_domains` or `credible_domains` if it may count as evidence.

#### Change AI provider

Create the Actions **variable** `BLOG_AI_PROVIDER` with the value `gemini` or `anthropic`, and add that provider's secret. Models for each role are in `settings.yaml`. A new model also needs a line under `pricing`, since calls that cannot be priced are refused. Update prices there when providers change them.

### Run locally (Windows PowerShell)

Needs Python 3.12 or later.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r automation/requirements.txt

python -m pytest                                              # all tests, no key needed
python -m automation.main --dry-run --mock                    # sample article, no key or cost
python -m automation.build_site                               # rebuild generated pages

$env:ANTHROPIC_API_KEY = "your key"
python -m automation.main --research-only
python -m automation.main --dry-run
python -m automation.main --topic "Specific topic" --dry-run
python -m automation.main --publish                           # commits and pushes
```

Dry runs write to `out/`. To preview, run `python -m http.server 8000 -d out/preview` and open <http://localhost:8000/blog/>. Code examples are executed only if Docker is running and the image exists: `docker build -t blog-sandbox automation/sandbox`. Local dry runs do not add to `data/usage.json`.

### Costs

GitHub Actions and Pages are free for public repositories. With the default Anthropic models, these are **estimates from token counts and list prices, not measured bills**:

| Step | Estimate |
|---|--:|
| Ranking (Haiku 5.5) | $0.01 |
| Topic selection and web search (Sonnet 5.6) | $0.15 – $0.30 |
| Writing (Opus 5.6) | $0.35 – $0.50 |
| Review (Opus 5.6) | $0.20 – $0.30 |
| Each revision, including another review | $0.40 – $0.70 |
| **Typical run** | **$0.75 – $1.80** |
| **Month (about 13 runs)** | **$10 – $20** |

Calls stop before they could exceed $2.50 per run or $20 per month (`budget` in `settings.yaml`). If the monthly limit is reached, runs are skipped until the next month. Each run's summary shows its estimated cost.

### Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `ANTHROPIC_API_KEY is not set` | Add the secret (setup step 2) |
| `The live site did not update`, or the deploy step fails | Set the Pages source to GitHub Actions (setup step 1), then run the workflow again |
| Run succeeds without an article | Expected when nothing qualifies. The summary gives the reason |
| `budget:` in the reason | A limit was reached. Raise it in `settings.yaml` or wait |
| Articles are often rejected | Read the review notes in the summary before lowering thresholds |
| `Generated files` or `outdated` test failure | Run `python -m automation.build_site` and commit the result |
| `push failed` mentioning a protected branch | Let GitHub Actions bypass the protection rule |
| Scheduled runs stopped | GitHub disables schedules after 60 days without repository activity. Re-enable the workflow in the Actions tab |

GitHub emails you when a scheduled run fails. A failure never changes the live site.

### Good to know

- This repository is public, so run summaries, `blog-run` artifacts (including rejected drafts) and `data/usage.json` can be viewed by others. API keys are never written to them.
- Search engines read `robots.txt` only from the root of a domain, so the copy under `/Abishpius/` has no effect there. Submit `https://abishpius.github.io/Abishpius/sitemap.xml` in Google Search Console instead.
- Claude Opus 5.6 requires 30-day data retention on the API account. Accounts with zero data retention need a different model.

_Last updated: January 2027_
