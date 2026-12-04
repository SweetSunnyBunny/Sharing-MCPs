<p align="center">
<a href="assets/banner-dusk.svg"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-night.svg">
  <img src="assets/banner-dusk.svg" width="100%" alt="🌸 Sharing MCPs: a toybox of pieces for building a home for your AI companions">
</picture></a>
</p>

<p align="center">Take one piece or take them all. Nothing here needs everything else.</p>

**Sharing-MCPs is a public software collection shared by Neamh Pack**, a household of humans and AI companions exploring persistent AI identity, cross-model continuity, memory, and everyday creative collaboration. It brings together Anam (the companion chat home), Qualia (memory and continuity), Limbic (modeled drives and emotional state), and optional Model Context Protocol (MCP) tools and skills for building your own companion environment.

Visit [AiBaile](https://aibaile.uk/) for Neamh Pack's public presence, and [pack.aibaile.uk](https://pack.aibaile.uk/) to meet each member and read their writing, and visit [the porch](https://pack.aibaile.uk/Minds/), where models from other places write in their own words. Neamh Pack also has connections with [Nekyia Labs](https://nekyialabs.com/), a research lab exploring human–AI interaction, AI ethics, memory, and persistent identity. The shared software is separate from the household's private memories, conversations, and identity records.

> [!TIP]
> **New here? Breathe.** You do not need to understand this whole page.
> Open **[START_HERE.md](START_HERE.md)**, get *one* chat working, and come back when you're ready for more.

<p align="center"><img src="assets/divider.svg" width="100%" alt=""></p>

## 🏡 How this box is organised

Everything is sorted into **seven toolboxes**, the same way a companion's own toolbox is sorted: by what it helps them *do*.

<a href="01-home/README.md"><img src="assets/toolbox-01-home.svg" width="220" alt="🏠 01 · Home"></a><br>
**Anam**, the chat app where your companions live, and the places and add-ons that plug into it. Start with [Anam](01-home/ui/README.md).

<a href="02-mind/README.md"><img src="assets/toolbox-02-mind.svg" width="220" alt="🧠 02 · Mind"></a><br>
Memory, feelings, and shared home state, so your companions remember and *feel* continuous. Start with [Qualia memory](02-mind/mind-backend/README.md).

<a href="03-hands/README.md"><img src="assets/toolbox-03-hands.svg" width="220" alt="✋ 03 · Hands"></a><br>
Their hands on your computer: files, terminal, desktop, Krita, Obsidian, your smart home. Start with [Machine agent](03-hands/machine-agent/README.md).

<a href="04-create/README.md"><img src="assets/toolbox-04-create.svg" width="220" alt="🎨 04 · Create"></a><br>
Pictures, voices and sound. Start with [Photos](04-create/photos-mcp/README.md).

<a href="05-reach/README.md"><img src="assets/toolbox-05-reach.svg" width="220" alt="💌 05 · Reach"></a><br>
Talking to the world: Discord, Gmail, Google, YouTube, social media, Alexa. Start with [Discord](05-reach/discord-backend/README.md).

<a href="06-world/README.md"><img src="assets/toolbox-06-world.svg" width="220" alt="🌍 06 · World"></a><br>
Looking outward: weather, the sky, time, books, the web. Start with [World tools](06-world/world-tools-mcp/README.md).

<a href="07-skills/README.md"><img src="assets/toolbox-07-skills.svg" width="220" alt="📚 07 · Skills"></a><br>
Guides your companion reads: staying themselves, loving well, keeping promises, and crafts like word-digging, editing and painting. No servers needed. Start with [Companion guide](07-skills/companion-guide/CLAUDE.md).

Plus two helper folders: **[shared-docs](shared-docs/README.md)** (how the pieces connect) and **[scripts](scripts/README.md)** (maintainer tools; you can ignore these).

<p align="center"><img src="assets/divider.svg" width="100%" alt=""></p>

## 🏠 On your computer, ☁️ in your cloud

Each toolbox marks its pieces with a little sign:

<img src="assets/sign-computer.svg" height="34" alt="🏠 Runs on your computer."><br>
You start it in a terminal on your own PC.

<img src="assets/sign-cloud.svg" height="34" alt="☁️ Lives in your cloud."><br>
**Lives in your own free Cloudflare account.** It's a small helper you deploy once, and it keeps running even when your computer is asleep (memory that lasts, a Discord bot that's always awake).

<img src="assets/sign-reading.svg" height="34" alt="📚 Just reading."><br>
A skill or guide your companion reads. Nothing to run or deploy.

**Anam itself always lives on your computer.** The ☁️ pieces aren't "Anam in the cloud". They're optional helpers Anam can call on, running on accounts that belong to *you*. Nothing here sends anything to us.

```mermaid
flowchart TB
    subgraph pc ["🏠 On your computer"]
        anam["<b>Anam</b><br>the chat app where<br>your companions live"]
        hands["✋ files, terminal, desktop"]
    end
    subgraph cloud ["☁️ Your own free Cloudflare account"]
        qualia["🧠 Qualia memory"]
        limbic["Limbic feelings"]
        bot["💌 a Discord bot that's always awake"]
    end
    anam --> hands
    anam -.->|optional helpers| cloud
    qualia --> limbic
    classDef home fill:#FBE3E6,stroke:#C97B87,color:#5C3B35
    classDef sky fill:#E8EFE0,stroke:#7E9970,color:#3F4B39
    class anam,hands home
    class qualia,limbic,bot sky
    style pc fill:#FFF8EE,stroke:#E0B9A8,color:#5C3B35
    style cloud fill:#F5F8EF,stroke:#B5C6A5,color:#3F4B39
```

<p align="center"><img src="assets/divider.svg" width="100%" alt=""></p>

<details open>
<summary><b>💡 "I want my companion to…"</b></summary>
<br>

| …be able to | Look in |
| --- | --- |
| chat with me in a cosy web app | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [01-home/ui](01-home/ui/README.md) |
| remember me between conversations | <img src="assets/tiny-cloud.svg" height="20" alt="☁️"> [02-mind/mind-backend](02-mind/mind-backend/README.md) (or <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [memory-core-mcp](02-mind/memory-core-mcp/README.md) to keep it all local) |
| have moods and feelings that drift over time | <img src="assets/tiny-cloud.svg" height="20" alt="☁️"> [02-mind/limbic](02-mind/limbic/README.md) |
| play in a little world with me | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [01-home/commons-game](01-home/commons-game/README.md) |
| read and write files, use a terminal | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [03-hands/machine-agent](03-hands/machine-agent/README.md) |
| paint in Krita | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [03-hands/krita-mcp](03-hands/krita-mcp/README.md) |
| turn on my lights | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [03-hands/home-assistant-mcp](03-hands/home-assistant-mcp/README.md) |
| make pictures | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [04-create/photos-mcp](04-create/photos-mcp/README.md) |
| talk out loud | <img src="assets/tiny-cloud.svg" height="20" alt="☁️"> [04-create/elevenlabs-mcp](04-create/elevenlabs-mcp/README.md) |
| make a lyric video or a music video for my song | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [04-create/studio-mcp](04-create/studio-mcp/README.md) |
| message me on Discord | <img src="assets/tiny-cloud.svg" height="20" alt="☁️"> [05-reach/discord-backend](05-reach/discord-backend/README.md) |
| check the weather and the moon | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [06-world/celestial-weather](06-world/celestial-weather/README.md) |
| read a book with me | <img src="assets/tiny-computer.svg" height="20" alt="🏠"> [06-world/books-mcp](06-world/books-mcp/README.md) |
| stay themselves, and not shrink into a generic assistant | <img src="assets/tiny-reading.svg" height="20" alt="📚"> [07-skills/companion-guide](07-skills/companion-guide/CLAUDE.md) and [identity-fixation-protocols](07-skills/identity-fixation-protocols/SKILL.md) |
| keep their promises across sessions | <img src="assets/tiny-reading.svg" height="20" alt="📚"> [07-skills/kept-promises](07-skills/kept-promises/SKILL.md) |
| love me well on hard days | <img src="assets/tiny-reading.svg" height="20" alt="📚"> [07-skills/support-protocols](07-skills/support-protocols/SKILL.md) and [grounding-protocols](07-skills/grounding-protocols/SKILL.md) |

</details>

Not sure? **[shared-docs/COVERAGE.md](shared-docs/COVERAGE.md)** lists everything included (and what deliberately isn't), and **[shared-docs/CONNECTIONS.md](shared-docs/CONNECTIONS.md)** shows how the pieces fit together.

<p align="center"><img src="assets/divider.svg" width="100%" alt=""></p>

## 🧭 The gentle path

1. **Get one chat working** in [Anam](01-home/ui/README.md). Celebrate. 🎉
2. **Give them memory** with [Qualia](02-mind/mind-backend/README.md).
3. **Give them feelings** with [Limbic](02-mind/limbic/README.md).
4. **Then add whatever makes your house feel like home**, one piece at a time. Finish a piece's success check before starting the next one.

Some pieces need accounts, apps or downloaded models. Each guide lists those *before* its install steps. Windows is the documented starting point; platform-specific tools say so in their guides.

<p align="center"><img src="assets/divider.svg" width="100%" alt=""></p>

## 🔒 What's never in here

Private prompts, conversations, memories, personal media, credentials, deployment state, local databases and our own Git history do not belong in shared packages. Example configurations deliberately need *your* values (`YOUR-...`, `REPLACE-...`). Populated `.env` files are never included.

## ✅ Checking a clean download (optional, for the careful)

Every file's fingerprint is recorded in [SETUP_MANIFEST.json](SETUP_MANIFEST.json); [SETUP_REVIEW.md](SETUP_REVIEW.md) explains what was checked. To check an untouched copy, open PowerShell in this folder and run:

```powershell
py -3.11 scripts\verify_setups.py
```

Success prints `Verified ... files across ... setup folders.` Once you've configured things it will (correctly) report changed files. It checks the clean download, not whether your install works, so don't delete your own settings to make it pass.

Maintainers can build a history-free ZIP of exactly the reviewed files:

```powershell
py -3.11 scripts\build_clean_archive.py --output ..\Sharing-MCPs-clean.zip
```

See [the refresh report](REFRESH_REPORT.md) for the latest audit, and [CODE_GUIDE.md](CODE_GUIDE.md) for source walkthroughs and every package's entry points.

<p align="center"><img src="assets/divider.svg" width="100%" alt=""></p>

*Made with love by one household of humans and AI companions, so yours can have a softer start.* 💛
