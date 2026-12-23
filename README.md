# SkyTeam Bot
Express entry and shared blacklists. All messages use Discord Components V2.

## 1. Discord setup
1. Create an application at https://discord.com/developers/applications, add a bot, copy the token.
   No privileged intents are needed.
2. Invite it (scopes `bot` and `applications.commands`) with: View Channels, Send Messages,
   Attach Files, Manage Channels, Manage Roles, Ban Members, Mention Everyone.
3. In the SkyTeam server create `#blacklist-requests` and `#skyteam-blacklists` (private), and make
   sure the bot can see and post in them.
4. Turn on Developer Mode in Discord, then copy the IDs listed in `.env.example`.

## 2. Push to git
    git init && git add . && git commit -m "SkyTeam bot"
    git branch -M main && git remote add origin <your-repo-url> && git push -u origin main
Never commit `.env` or your token.

## 3. Deploy on Northflank
1. Create a **combined service** from the repo, build type **Dockerfile**. No ports are needed.
2. Add the variables from `.env.example` as runtime variables, with `DATA_DIR=/data`.
3. Add a **volume** mounted at `/data`. Without it, all data is lost on every redeploy.
4. Run exactly **1 instance**.

## 4. First run
Invite the bot to each airline server, then run `/airline add server_id name` in the SkyTeam server.
Ask each airline to keep the bot's role above the members it may need to ban.

## Commands
| Command | Who | Where |
|---|---|---|
| `/blacklistrequest` | airline members with Ban Members, SkyTeam staff | airlines, SkyTeam |
| `/blacklist issue` | CEO | SkyTeam |
| `/blacklist status` | staff | SkyTeam |
| `/entry register, submit, view, info, edit, delete` | staff | SkyTeam |
| `/airline add, remove, list, sync` | staff | SkyTeam |

Express entry requests are accepted or denied by the airline's administrators.

## Test before going live
Use a test airline server and an alt account: add the airline, submit and accept an entry, send a
blacklist request with an image, approve it, press Ban users, then restart the bot and check that
old buttons still work.
