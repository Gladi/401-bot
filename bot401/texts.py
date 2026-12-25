"""401-Bot - Texte (Englisch, gemeinsame Sprache des 401-Servers). Platzhalter in {geschweiften Klammern}."""

T = {
    "error": "⚠️ Something went wrong. Please try again or contact an admin.",
    "admin_only": "🔒 Only server admins can do this.",
    # /setup
    "setup_saved": "✅ Saved: {items}",
    "setup_draft_channels_locked": "⚠️ The territory selection for season {season} has started - these channels cannot change until it ends: {items}. Nothing was saved.",
    "setup_cards_moved": "📦 {n} card(s) moved to the new channel(s). The old ones are deleted (retried every 10 minutes if Discord refuses).",
    "setup_nothing": "ℹ️ Nothing given - nothing was changed.",
    "setup_role_twice": "⚠️ Each bot role needs its own Discord role - one role cannot be used for two of them. "
                        "Nothing was changed.",
    "setup_title": "⚙️ 401-Bot - settings",
    "setup_roles": "Roles", "setup_channels": "Channels", "setup_unset": "– not set –",
    "setup_checks": "Checks", "setup_ok": "✅ Everything is set up.",
    "setup_missing": "Missing: {items}",
    "setup_hierarchy": "The bot's role must be above these roles: {items}",
    "setup_perm": "Missing permissions: {items}",
    "setup_forums": "Alliance forums", "setup_forums_value": "{found} found in the category · without forum (→ "
                                                            "unrepresented): {without}",
    "setup_sheet": "Google Sheet",
    "setup_sheet_value": "{alliances} alliances · {types} active report types · last sync {when}",
    "setup_sheet_never": "not synced yet",
    "setup_tickets_visible": "{channel}: @everyone must be able to see the channel and send messages in threads (but "
                             "not post or create threads) - otherwise players cannot be added to their private ticket.",
    "setup_change_nickname": "These roles may change their own nickname: {roles} - remove \"Change Nickname\" so "
                             "names only change through the bot (Update name) and stay matched with stfc.pro.",
    "setup_sheet_errors": "⚠️ {count} problem(s) in the sheet - see the bot admin channel or run /sync",
    # Sheet
    "sync_done": "✅ Sheet synced: {alliances} alliances, {types} active report types.",
    "sync_failed": "⚠️ Could not read the Google Sheet ({reason}). The bot keeps using the last valid data.",
    "sync_problems_title": "⚠️ Problems in the Google Sheet",
    "sync_problems_footer": "Rows with problems are ignored until they are fixed. The bot checks again every {minutes} "
                            "minutes, or run /sync.",
    "sync_problems_none": "✅ The Google Sheet has no problems any more.",
    # feste Nachrichten
    "panels_posted": "✅ Posted/updated: {items}",
    "panels_missing": "⚠️ Set the channels first (`/setup channels`): {items}",
    "panel_verify_title": "✅ Verification",
    "panel_verify_text": "New here? Click **Verify** and enter your alliance tag, your in-game name and a **screenshot "
                         "of your in-game profile**. An admin or your alliance's Admiral checks it and gives you "
                         "access.\n\nNo alliance? Just leave the tag empty. Players from other servers are welcome "
                         "as guests - enter your server too.",
    "panel_verify_button": "Verify",
    "panel_name_title": "✏️ Update your name",
    "panel_name_text": "Changed your name or alliance in the game? Click **Update name** and enter your alliance tag and "
                       "your in-game name - the bot checks them on stfc.pro and updates your nickname.\n\n"
                       "The bot also follows name and alliance changes once a day by itself.\n\n"
                       "Want your pronouns behind your name? Click **Pronouns**.",
    "panel_name_button": "Update name",
    "panel_pronouns_button": "Pronouns",
    "pronouns_pick": "🏷️ Which pronouns should be shown behind your name? Example: `[TAG] Name (she/her)`",
    "pronouns_placeholder": "Pick your pronouns",
    "pronouns_none": "None (remove)",
    "pronouns_not_linked": "ℹ️ Please use **Update name** first - the bot needs your game name.",
    "pronouns_too_long": "⚠️ With pronouns your nickname would be longer than 32 characters (Discord limit), so they are "
                         "left out. They stay saved and appear as soon as they fit.",
    "panel_report_title": "🚨 Report an RoE violation",
    "panel_report_text": "Diplomats and Admirals report RoE violations here: click **Report an issue** and enter the "
                         "alliance tag and in-game name of the player, the kind of violation, a short description and "
                         "screenshots.\n\nThe report goes to the alliance's RoE forum and pings its diplomats. "
                         "Alliances without a forum: the report goes to the unrepresented forum and is deleted after "
                         "a few days. Every report is logged.",
    "panel_report_button": "Report an issue",
    "panel_roe_title": "📜 RoE confirmation",
    "panel_roe_text": "Alliances confirm here that they have read the **Rules of Engagement (RoE)** and follow them.\n\n"
                      "Only the alliance's **Admiral**, **Vice Admiral** or a **Commodore** assigned by them can confirm. "
                      "After the confirmation your alliance gets its own RoE reports forum.",
    "panel_roe_button": "Confirm RoE for your alliance",
    # Formular
    "verify_title": "Verification",
    "verify_tag": "Alliance tag", "verify_tag_hint": "Your alliance in the game, e.g. ABC - leave empty if you have none",
    "verify_name": "In-game name", "verify_name_hint": "Exactly as in the game",
    "verify_server": "Server", "verify_server_hint": "Only if you are NOT on server 401, e.g. 78",
    "verify_shot": "Profile screenshot", "verify_shot_hint": "A screenshot of your in-game profile",
    "verify_bad_input": "⚠️ Please check your input: the tag may only contain letters and digits (max. 6), the "
                        "server must be a number and the name must not be empty.",
    "verify_no_shot": "⚠️ Please attach a screenshot of your in-game profile.",
    "verify_already": "ℹ️ You are already verified.",
    "verify_in_progress": "⏳ You already have a verification ticket - please wait for it to be checked.",
    "verify_pending": "ℹ️ You already have a verification ticket: {thread}",
    "verify_created": "✅ Thanks! Your ticket: {thread} - an admin or your Admiral will check it soon.",
    "verify_no_alliance": "🔎 There is no alliance **[{tag}]** on server {server} on stfc.pro. Please check the tag. "
                          "New alliances can take up to 48 hours to appear on stfc.pro.",
    "verify_not_found": "🔎 **{name}** is not in **[{tag}]** on stfc.pro. Pick your name below - or check the spelling "
                        "(exactly as in the game).",
    "verify_not_found_none": "🔎 **{name}** is not in **[{tag}]** on stfc.pro. Please check the spelling (exactly as in "
                             "the game). Just joined? stfc.pro can be up to 48 hours behind - please try again later.",
    "verify_pick": "Pick your in-game name",
    "verify_manual_hint": "If you are sure your details are right (stfc.pro can be up to 48 hours behind), click "
                          "**Request manual check** - an admin will check your screenshot.",
    "verify_not_configured": "⚠️ Verification is not set up yet - please contact an admin.",
    # Ticket
    "ticket_title_member": "🆕 Verification · member", "ticket_title_guest": "🆕 Verification · guest",
    "ticket_title_name": "🔁 Name change · manual check",
    "ticket_user": "Discord", "ticket_name": "In-game name", "ticket_alliance": "Alliance", "ticket_server": "Server",
    "ticket_stfc": "stfc.pro", "ticket_approvers": "Can approve",
    "ticket_nickname": "New nickname", "ticket_none": "–",
    "stfc_found": "✅ found · {rank} · level {level} · in alliance since {joined}",
    "stfc_profile": "🔗 stfc.pro profile attached by an admin · level {level}{rank}",
    "stfc_unavailable": "⚠️ stfc.pro was not reachable - please check the screenshot",
    "stfc_not_found": "⚠️ not found on stfc.pro - manual check by the admins (screenshot)",
    "stfc_no_check": "ℹ️ not checked (no server/alliance given) - please check the screenshot",
    "approvers_alliance": "Admins, Admiral and Vice Admiral of [{tag}]",
    "approvers_admins": "Admins only",
    "approvers_manual": "Admins only (manual check)",
    "approvers_new_alliance": "Admins only - [{tag}] is not registered yet",
    "ticket_new_admiral": "🆕 New alliance **[{tag}]** - stfc.pro shows this player as its **Admiral**. "
                          "\"Approve + register as Admiral\" also adds the alliance to the sheet.",
    "ticket_intro": "{user}, this is your verification ticket. {approvers} will check it here.",
    "ticket_intro_name": "{user}, stfc.pro does not show your new name/alliance yet, so {approvers} will check your "
                         "screenshot here.",
    "btn_profile": "stfc.pro link",
    "profile_title": "stfc.pro profile",
    "profile_link": "Link or player ID",
    "profile_link_hint": "Search the player on stfc.pro and paste the link of the player page",
    "profile_bad": "⚠️ That is not a stfc.pro player link (https://stfc.pro/players/…) or player ID.",
    "profile_not_found": "⚠️ stfc.pro has no player page for ID {id} right now (or it cannot be reached).",
    "profile_taken": "⚠️ {player} is already linked with {member} - nothing changed.",
    "profile_no_alliance": "no alliance",
    "profile_attached": "🔗 {admin} attached the stfc.pro profile: **{name}** · {where} · server {server} · level "
                        "{level} · {link}",
    "profile_entered": "ℹ️ Name entered in the form: {name}",
    "profile_done": "✅ Ticket updated - please check the card and decide with Approve or Reject.",
    "btn_approve": "Approve", "btn_register": "Approve + register as Admiral", "btn_reject": "Reject",
    "btn_resubmit": "Submit again",
    "ticket_denied": "🔒 Only admins and the Admiral or Vice Admiral of this alliance can decide.",
    "ticket_denied_admins": "🔒 Only admins can decide this ticket.",
    "ticket_closed": "ℹ️ This ticket was already decided.",
    "ticket_user_gone": "⚠️ The person has left the server.",
    "reject_title": "Reject verification", "reject_reason": "Reason (the player will see it)",
    "reject_first": "❌ Rejected by {user}: {reason}\n{player}, you can fix this once - click **Submit again**. "
                    "Without a new submission the ticket is closed in 48 hours.",
    "reject_final": "❌ Rejected by {user}: {reason}\n{player}, your verification was rejected. This ticket is "
                    "closed and will be deleted in 48 hours - if you have questions, please contact an admin.",
    "resubmit_only_user": "🔒 Only the player can submit again.",
    "resubmitted": "🔄 {user} submitted again.",
    "vlog_add_failed": "{reason} - check the permissions of the "
                       "tickets channel (/setup show).",
    "approved_nick_failed": "⚠️ The nickname could not be set (role above the bot or server owner) - please set "
                            "it by hand to **{nick}**.",
    # Log
    # Verification-Log (Embeds wie Tickets v2)
    "vlog_t_approved": "Verification Approved", "vlog_t_name_approved": "Name Change Approved", "vlog_t_rejected": "Verification Rejected",
    "vlog_t_rejected_retry": "Verification Rejected (may submit again)", "vlog_t_closed": "Ticket Closed",
    "vlog_f_id": "🆔 Ticket ID", "vlog_f_opened": "👤 Opened By", "vlog_f_closed": "🔒 Closed By",
    "vlog_f_time": "🕐 Open Time", "vlog_f_name": "🎮 In-game name", "vlog_f_alliance": "🛡️ Alliance",
    "vlog_f_nick": "🏷️ Nickname", "vlog_f_roles": "🎭 Roles", "vlog_f_stfc": "🔎 stfc.pro",
    "vlog_f_reason": "📝 Reason", "vlog_f_note": "⚠️ Note", "vlog_f_registered": "🆕 New alliance",
    "vlog_t_unverified": "Verification Removed", "vlog_f_removed_roles": "🎭 Roles removed",
    "vlog_registered": "[{tag}] was added to the sheet with this player as Admiral",
    "vlog_r_expired": "No new submission within 48 hours", "vlog_r_left": "Left the server",
    "vlog_stfc_found": "✅ found", "vlog_stfc_unavailable": "⚠️ not reachable", "vlog_stfc_no_check": "– not checked",
    "vlog_stfc_not_found": "⚠️ not found - checked by hand",
    "vlog_stfc_profile": "🔗 profile attached by an admin",
    # Unverify
    "unverify_title": "Unverify member", "unverify_reason": "Reason (only for the log)",
    "unverify_bot": "ℹ️ Bots cannot be unverified.",
    "unverify_done": "✅ {user} is unverified now and can verify again with the Verify button.",
    "unverify_still_leader": "⚠️ The person is still Admiral/Vice Admiral of {tags} in the sheet - a notice with \"Remove "
                             "from sheet\" was posted in the bot admin channel.",
    "unverify_partial": "⚠️ Some roles or the nickname could not be changed - the bot's role must be above them.",
    # Namensänderung
    "rename_title": "Update name",
    "rename_verify_first": "🔒 Please verify first: {channel}",
    "rename_unavailable": "⚠️ stfc.pro is not reachable right now, so your name cannot be checked. Please try again "
                          "later.",
    "rename_done": "✅ Your nickname is now **{nick}**.",
    "rename_manual_hint": "Just changed your name or alliance? stfc.pro can be **up to 48 hours** behind. Pick your "
                          "name above if it is listed, or click **Request manual check** and send a screenshot of your "
                          "in-game profile - an admin or the Admiral of the alliance will confirm it.",
    "btn_manual_check": "Request manual check", "rename_manual_title": "Manual check",
    "rename_manual_shot_hint": "A screenshot of your in-game profile with name and alliance",
    "rename_ticket_pending": "ℹ️ You already have an open ticket - please wait until it is decided.",
    "rename_revoked": "ℹ️ Your roles from your old alliance ({tags}) were removed - your new Admiral can give you "
                      "roles again.",
    "nlog_t_updated": "Name Updated", "nlog_t_moved": "Alliance Changed", "nlog_t_left": "Left Alliance",
    "nlog_f_member": "👤 Member", "nlog_f_old": "✏️ Old name", "nlog_f_new": "🏷️ New name", "nlog_f_source": "🔄 Source",
    "nlog_f_removed": "🎭 Roles removed",
    "nlog_s_button": "Update name button", "nlog_s_daily": "Daily stfc.pro check",
    "admiral_linked": "This player is linked to a Discord account. Admins: update the sheet with the button.",
    "admiral_unlinked": "No Discord account is linked to this player yet - please update the sheet by hand once they "
                        "are verified.",
    "btn_update_sheet": "Update sheet", "btn_register_alliance": "Register alliance",
    "admiral_register": "This alliance is not in the sheet yet. Admins: add it with this player as Admiral with the "
                        "button.",
    "admiral_role_failed": "⚠️ The Discord role {role} could not be changed - the bot's role must be above it.",
    "btn_remove_leader": "Remove from sheet", "pos_admiral": "Admiral", "pos_deputy": "Vice Admiral",
    "leader_no_alliance": "no alliance (or not verified any more)",
    "leader_removed": "✅ Removed from the sheet by {user}.",
    "admiral_outdated": "ℹ️ This notice is outdated - please check the sheet by hand.",
    "admiral_updated": "✅ Sheet updated by {user}.",
    # Rollenvergaben
    "grant_not_allowed": "🔒 This role cannot be given by Admirals.",
    "grant_not_configured": "⚠️ The role {role} is not set up (/setup roles).",
    "grant_limit": "⚠️ [{tag}] already has {limit} × {role} - remove one first.",
    "grant_already": "ℹ️ This person already has {role} for this alliance.",
    "rolelog_remove_failed": "⚠️ Discord refused to remove the role - please remove it by hand.",
    "grant_failed": "⚠️ Discord refused to give {role} - the bot's role must be above it.",
    "by_bot": "the bot",
    # RoE-Meldungen
    "report_not_configured": "⚠️ Reports are not set up yet - please contact an admin.",
    "report_denied": "🔒 Only Diplomats (assigned by their Admiral) and the Admiral or Vice Admiral of an alliance registered "
                     "with the bot can report.",
    "report_pick": "Which alliance do you report for?",
    "report_title": "RoE report from [{tag}]",
    "report_target": "Alliance tag of the player", "report_target_hint": "e.g. ABC",
    "report_player": "In-game name of the player", "report_player_hint": "Exactly as in the game",
    "report_rule": "Kind of violation", "report_description": "What happened? (short)",
    "report_shots": "Screenshots", "report_shots_hint": "Up to 5 images",
    "report_bad_input": "⚠️ Please enter the alliance tag (letters and digits, max. 6) and the player's name.",
    "report_own": "⚠️ You cannot report your own alliance.",
    "shot_too_big": "⚠️ The screenshot is too large (max. 9 MB) - please send a smaller image.",
    "report_too_big": "⚠️ The screenshots are too large together (max. 9 MB) - please send fewer or smaller images.",
    "report_unknown_tag": "🔎 There is no alliance **[{tag}]** in the sheet or on stfc.pro. Did you mean: {hints}?",
    "report_unknown_player": "🔎 **{player}** is not in **[{tag}]** on stfc.pro. Did you mean: {hints}?",
    "report_cancelled": "Report cancelled.",
    "report_failed": "⚠️ The report could not be posted - please contact an admin.",
    "report_done": "✅ Report **{id}** posted: {thread}",
    "report_done_unrep": "✅ Report **{id}** posted: {thread} - the alliance has no forum, so the report is in the "
                         "unrepresented forum and will be deleted after {days} days (it stays in the log).",
    "report_done_nobody": "✅ Report **{id}** posted: {thread} - **[{tag}]** has no Diplomats and no active Admiral "
                          "registered, so it is not RoE compliant right now. The report is in the unrepresented forum "
                          "and will be deleted after {days} days (it stays in the log).",
    "report_embed_title": "🚨 {id} · {rule}",
    "report_f_player": "Player", "report_f_by": "Reported by",
    "report_f_target_player": "Reported player", "report_f_target": "Reported alliance",
    "report_f_reporting": "Reporting alliance",
    # Abschluss (beide Seiten)
    "btn_progress": "Under investigation", "btn_resolve": "Mark as resolved",
    "btn_agree": "Agree", "btn_decline": "Decline",
    "report_closed": "ℹ️ This report is already closed.",
    "progress_denied": "🔒 Only the Diplomats, Admiral or Vice Admiral of **[{tag}]** can take this report.",
    "progress_already": "ℹ️ This report is already under investigation.",
    "progress_posted": "🔎 **[{tag}]** is looking into this ({user}).",
    "resolve_denied": "🔒 Only the Diplomats, Admiral or Vice Admiral of **[{a}]** or **[{b}]** can close this report.",
    "resolve_pending": "ℹ️ There is already an open request to close this report - waiting for the other side.",
    "resolve_asked": "✅ {user} (**[{tag}]**) proposes to close this report as resolved.\n📋 Reason: **{reason}**\n{ping} - "
                     "**[{other}]**, do you agree?",
    "resolve_self": "🔒 You asked to close this report - someone else from the other alliance has to answer.",
    "resolve_other_side": "🔒 Only **[{tag}]** (the other side) can answer this request.",
    "resolve_answered": "ℹ️ This request was already answered.",
    "resolve_declined": "✖️ Declined by {user} - the report stays open.",
    "resolve_agreed": "✅ Agreed by {user}.",
    "resolved_posted": "✅ **Resolved** - **[{a}]** and **[{b}]** agreed. The thread is closed now.",
    "resolve_no_answer": "⌛ No answer in time.",
    "resolve_reminder": "⏰ {ping} - **[{other}]**, please answer the request above with **Agree** or **Decline**. "
                        "Without an answer the report counts as resolved in {left} day(s).",
    "resolved_silent": "✅ **Resolved** - **[{other}]** did not answer within {days} days. The thread is closed now.",
    "inactive_warning": "⏳ {ping} No activity here for {days} days. This report will be closed as **unsolved** in "
                        "{left} day(s) - write here or use the buttons to keep it open.",
    "inactive_closed": "⌛ Closed as **unsolved** - no activity for {days} days. The thread is locked now.",
    "decline_title": "Decline closing", "decline_reason": "Reason (optional)",
    "resolution_line": "📋 Reason: **{reason}**",
    "resolve_title": "Mark as resolved", "resolve_reason": "Why is this report resolved?",
    "resolve_details": "Details", "resolve_details_hint": "Required for \"Other\", optional otherwise.",
    "resolve_other_missing": "⚠️ Please describe the reason when you pick **Other** - nothing was sent.",
    "res_apology": "Apology sent", "res_false": "False report / unrelated", "res_kicked": "Player kicked / left alliance",
    "res_zero": "Proven 0-node", "res_other": "Other (describe below)",
    # RoE-Bestätigung
    "roe_not_configured": "⚠️ The RoE confirmation is not set up yet - please contact an admin.",
    "roe_denied": "🔒 Only the Admiral or Vice Admiral of an alliance registered with the bot, or a Commodore assigned by "
                  "them, can confirm the RoE. Your alliance is not registered yet? Please contact an admin.",
    "roe_pick": "Which alliance do you confirm the RoE for?",
    "roe_already": "ℹ️ **[{tag}]** already confirmed the RoE on {when} ({by}). Forum: {forum}",
    "roe_title": "RoE confirmation [{tag}]",
    "roe_check": "We have read the RoE and follow them", "roe_check_hint": "Required - tick the box",
    "roe_comment": "Comment (optional)",
    "roe_unchecked": "⚠️ Please tick the box to confirm the RoE.",
    "roe_done": "✅ RoE confirmed for **[{tag}]**. Your alliance forum: {forum}",
    "roe_done_no_forum": "✅ RoE confirmed for **[{tag}]**. ⚠️ The forum could not be created ({reason}) - the admins "
                         "were informed.",
    "roe_card_title": "📜 RoE confirmed · [{tag}] {name}",
    "roe_card_by": "Signed by", "roe_card_comment": "Comment", "roe_card_forum": "Forum",
    # Gebietswahl (Territory Draft)
    "draft_btn_submit": "Submit territories", "draft_btn_community": "Suggest: community",
    "draft_btn_isogenite": "Suggest: isogenite",
    "draft_suggest_community": "🤝 **Suggestion (community):** full count, no isolated territories, the following "
                               "ranks should still get their full count.",
    "draft_suggest_isogenite": "⛏️ **Suggestion (isogenite):** full count, every isogenite grade if possible "
                               "(1⇴ T1, 2⇴ T2, 3⇴ T3), then the higher grades.",
    "draft_suggest_none": "ℹ️ The bot finds no valid selection - please enter your territories yourself.", "draft_btn_keep": "[{tag}] claims = takes Qoda",
    "draft_btn_pass": "[{tag}] passes on Qoda", "draft_map": "Map",
    "draft_map_link": "🗺️ [Open the current map on territory.lol]({url})",
    "draft_posted_late": "ℹ️ Posted late - the first attempt to post this had failed.",
    "draft_modal_title": "Territories for [{tag}]", "draft_modal_label": "Up to {count} territories",
    "draft_modal_hint": "Names (e.g. Perim, Tefkari, Hoobishan) or your territory.lol link",
    "draft_modal_placeholder": "Perim, Tefkari, Hoobishan  - or -  https://territory.lol/?d=…",
    "draft_cancelled_pick": "Nothing was saved - submit again whenever you are ready.",
    "draft_running": "ℹ️ A territory selection is already running - see /draft status.",
    "draft_none": "ℹ️ No territory selection is running.",
    "draft_not_running": "ℹ️ The territory selection is not running right now.",
    "draft_starting": "ℹ️ The territory selection is starting right now - please try again in a minute.",
    "draft_not_paused": "ℹ️ The territory selection is not paused.",
    "draft_already_paused": "ℹ️ The territory selection is already paused by an admin.",
    "draft_pause_added": "⏸️ The territory selection was already paused for another reason – it now also waits for "
                         "`/draft resume`.",
    "draft_log_pause_added": "⏸️ {user} also paused the territory selection by hand (it was already paused).",
    "draft_resume_confirm": "⚠️ The territory selection is also paused for: **{reasons}** – those admin cards are "
                            "still open. Resume anyway? (The cards stay open.)",
    "draft_log_resume_forced": "▶️ {user} resumed the territory selection although admin cards were still open.",
    "draft_click_paused": "⏸️ The territory selection is paused right now. Please try again when it continues.",
    "card_closed": "ℹ️ This card is closed.",
    "draft_ranking_changed_preview": "⚠️ The frozen ranking changed while this preview was open (frozen again or "
                                     "values applied) - nothing was started. Run /draft start again.",
    "draft_qoda_changed_on_card": "⚠️ Qoda A/B was changed on the admin card while this preview was open - nothing "
                                  "was started. Please run `/draft start` again to see the current preview.",
    "rank_btn_unchecked_start": "Start unchecked",
    "rank_btn_unchecked_wait": "Keep waiting (auto start)",
    "rank_late_t": "Season already started – territory selection not started",
    "rank_late_card": "The territory selection of season **{season}** would start now, but the season started on "
                      "{start}. The bot does not start it by itself after the season start. **Start now (late)** "
                      "starts it (with the usual checks); to drop it use /draft cancel (after the season start "
                      "/draft start can plan it again only with the frozen ranking and a double confirmation).",
    "rank_btn_late_start": "Start now (late)",
    "draft_log_late_start": "⚠️ {user} started the territory selection of season **{season}** after the season start.",
    "draft_log_unchecked_reachable": "ℹ️ Season **{season}**: stfc.pro answers (again) at the unchecked start - the "
                                     "frozen ranking is still compared with stfc.pro as usual (renames are applied, "
                                     "missing alliances skipped; see the next message).",
    "rank_unchecked_t": "stfc.pro unreachable – territory selection not started",
    "rank_unchecked_card": "The territory selection of season **{season}** is due, but stfc.pro has not answered since "
                           "the planned start (tried every 30 minutes). **Start unchecked** uses the frozen ranking "
                           "without checking for dissolved or merged alliances; **Keep waiting** goes on checking every "
                           "30 minutes and starts by itself once stfc.pro answers (a new card comes at the next 18:00 "
                           "UTC). The bot also starts by itself if stfc.pro answers while this card is open. Deadlines "
                           "only begin with the real start.",
    "draft_log_stfc_wait": "⏳ Season {season}: stfc.pro is unreachable - the territory selection waits and tries "
                           "again at {when} (at the latest until {cutoff}, then an admin card).",
    "draft_log_unchecked_wait": "⏳ {user} chose to wait - the bot checks stfc.pro every 30 minutes (next at {when}) "
                                "and starts by itself once it answers; a new card comes at {cutoff} at the latest.",
    "draft_log_unchecked_start": "⚠️ {user} started season {season} unchecked (stfc.pro unreachable).",
    "draft_log_restart_after_season": "⚠️ {id}: the Senate voted to restart the territory selection of season {season}, "
                                      "but the season has already started - no automatic restart. "
                                      "Please decide by hand.",
    "draft_is_waiting": "ℹ️ The territory selection for season {season} is waiting for an admin decision "
                        "(stfc.pro was not reachable at the start - see the card in the admin channel).",
    "draft_waiting_card": "waiting for an admin decision (card in the admin channel)",
    "draft_resume_qoda_confirm": "⚠️ The territory selection is not paused - it is waiting for the Qoda answers. "
                                 "Treat all open answers as **pass** (like a missed answer, rule 3.4.3) and continue now?",
    "draft_resume_qoda_wait": "⏳ The territory selection is waiting for the Qoda answers. Open answers can be "
                              "treated as pass from {when} on (one turn after the question, pauses not counted).",
    "draft_log_qoda_history_fix": "⚠️ Season **{season}**: this correction changes who took Qoda in a regular turn "
                                  "after both holders passed. The Qoda History row was written at the end of the "
                                  "selection - please set its \"Passed\" column by hand to: {passed}.",
    "draft_log_qoda_took_after_pass": "👑 Season **{season}**: [{tag}] passed on Qoda, but took Qoda in its regular "
                                      "turn (both holders had passed) - Qoda History counts this as holding Qoda "
                                      "(rule 3.1.1).",
    "draft_log_qoda_forced_pass": "⚠️ {user} treated the open Qoda answers as pass (side {sides}) and continued.",
    "draft_log_qoda_solo_hint": "ℹ️ **[{tag}]** kept its claim and now holds Qoda alone: it has the first pick for "
                                "Qoda (rule 3.4.1) and must take it (claim = taking Qoda) - the bot checks this.",
    "draft_resume_new_reason": "ℹ️ Still paused - a new reason came in meanwhile: {reasons}. Check it and run "
                               "/draft resume again.",
    "rank_log_hand_replaced": "⚠️ Season {season}: the hand-picked Qoda holder is no longer in the top - the start "
                              "uses the proposal A [{a}] · B [{b}].",
    "rank_log_start_recheck": "⏳ Season {season}: {tags} not found on stfc.pro at the start - checking again at {when} "
                              "before leaving them out. Use /draft cancel or the Qoda card if needed.",
    "draft_waiting_stfc": "stfc.pro unreachable - retrying, admin card at {until} at the latest",
    "draft_log_orphan_resumed": "⚠️ Season {season}: the territory selection was held without a start time or an "
                                "open card (bot restart right after a card click). It is due again now - if "
                                "stfc.pro is still down, a new card follows.",
    "draft_log_stfc_back": "✅ Season {season}: stfc.pro answers again - the card is closed and the territory "
                           "selection starts now.",
    "draft_cancel_raced": "ℹ️ The territory selection changed just now - please check it and run /draft cancel again.",
    "card_state_changed": "ℹ️ The state changed – card refreshed. Please check it again.",
    "draft_too_late": "⏰ The deadline for this turn has passed - the selection was not saved.",
    "draft_not_active": "ℹ️ This turn is over.",
    "draft_not_yours": "🔒 Only the Territory representative, Admiral or Vice Admiral of [{tag}] can do this.",
    "draft_stfc_down": "⚠️ stfc.pro is not reachable - please try again later.",
    "draft_bad_date": "⚠️ Please write dates like 2026-12-24 (or 24.12.2026) - without a time. The season starts at "
                      "20:00 UTC, a scheduled selection at 12:00 UTC.",
    "draft_start_past": "⚠️ draft_start (12:00 UTC) has already passed - leave it empty to start right away.",
    "draft_start_late": "⚠️ draft_start must be before season_start.",
    "draft_sheet_header": "⚠️ The sheet tabs Territory Draft / Qoda History have changed headers.",
    "draft_sheet_errors": "⚠️ Please fix the ranking in the sheet first:\n{errors}",
    "draft_no_map": "⚠️ No territory data - territory.lol is not reachable and there is no saved copy.",
    "draft_preview": "{head}\n{lines}\n\n{foot}",
    "draft_preview_head": "**Season {season}** starts {start} (map data: TC season {map}) · {hours} hours per turn",
    "draft_preview_foot": "**Qoda:** Alliance A = **{a}**, Alliance B = **{b}** (rule 3 - change it with "
                          "**Change Qoda**).\n{early}{go}",
    "draft_preview_part": "*(start preview, part {n} of {total})*",
    "draft_preview_now": "Click **Start** to begin right away.",
    "draft_preview_later": "Click **Start** to schedule the selection for {when}.",
    "draft_preview_early": "⚠️ **Rule 1.3.4:** the selection begins {days} days before the season, on {day}. This "
                           "start is earlier - click **Start anyway** if that is intended.\n",
    "draft_scheduled": "✅ The territory selection is scheduled for {when} - see /draft status, /draft cancel to "
                       "call it off.",
    "draft_is_scheduled": "ℹ️ The territory selection for season {season} is scheduled for {when} - see /draft "
                          "status, or /draft cancel first.",
    "draft_qoda_bad": "⚠️ [{tag}] is not among the alliances that pick territories.",
    "draft_qoda_same": "⚠️ Alliance A and Alliance B must be different.",
    "draft_started": "✅ The territory selection has started.",
    "draft_failed": "⚠️ The territory selection could not start - see the bot log channel. Fix the cause, then use "
                    "/draft cancel and /draft start again.",
    "draft_qoda_question": "## 👑 Qoda - Season {season}\nAlliance A: **[{a}]** · Alliance B: **[{b}]**\n{ping} "
                           "do you keep your Qoda claim or pass (rule 3.4)? **Claim = you take Qoda** (A picks "
                           "first, then B). Pass = you give up the claim (rule 3.4.3). The other alliances follow by "
                           "rank.",
    "draft_qoda_done": "ℹ️ This was already answered.",
    "draft_qoda_deadline_passed": "⏰ The deadline for this Qoda answer has passed - it counts as a pass.",
    "draft_log_qoda_timeout_again": "⏳ Season **{season}**: {tags} missed the Qoda deadline again after the undo - counted as pass, no second undo (once per alliance).",
    "draft_qoda_answer_keep": "👑 **[{tag}]** keeps the Qoda claim ({user}).",
    "draft_qoda_timeout_pass": "⏳ No Qoda answer from **{tags}** within one turn - counted as pass (rule 3.4.3).",
    "draft_qoda_extended": "⏳ Qoda answer from **{tags}**: more time until {when} ({user}).",
    "draft_qoda_reopened": "🔄 The Qoda question for **[{tag}]** is open again (the admins took back the pass by deadline) - please answer until {when}.",
    "draft_qoda_restored": "🔄 **[{tag}]** is back (restored by the admins) and keeps its Qoda claim - please answer the Qoda question until {when}.",
    "draft_qoda_reasked": "🔀 The two Qoda holders merged ([{tag}] is gone). **[{a}]** stays Qoda A, **[{b}]** is now Qoda B. Both are asked again - please answer the new Qoda question.",
    "draft_restore_turn_back": "↩️ **[{tag}]** is back on rank {rank} and picks first. [{other}] picks right after it with the time it had left (at least 1 hour).",
    "draft_merge_qoda_paused": "⏸️ Qoda holder **[{drop}]** merged into **[{keep}]** after both had picked. The territory selection pauses until [{keep}] decides which set to keep.",
    "draft_log_qoda_reasked": "Both Qoda holders merged ([{tag}] is gone): [{a}] stays Qoda A, next eligible Qoda B: [{b}]. Both are asked again with a new deadline.",
    "draft_log_restore_qoda_back": "Restore: [{tag}] gets its Qoda claim back (Qoda {side}) and is asked again.",
    "draft_log_restore_qoda_lost": "Restore: [{tag}] is back on its place, but its Qoda claim stays lost - the territory selection has already begun.",
    "draft_log_ranking_revoked": "Not in the ranking - RoE eligibility was revoked and not confirmed again: {tags}",
    "draft_log_qoda_timeout": "⏳ Season **{season}**: no Qoda answer from {tags} in time - counted as pass. The territory selection starts at the next 06:00 or 18:00 UTC that is at least 2 hours away; until then admins can take the pass back on the card.",
    "draft_qundo_btn": "Undo timeout pass ([{tag}])",
    "draft_qundo_card_t": "⏳ Qoda pass by deadline",
    "draft_qundo_card": "Season **{season}**: [{tag}] did not answer the Qoda question in time - counted as pass. The territory selection starts {when}. Until then you can take the pass back: [{tag}] is asked again with a new deadline (one turn).",
    "draft_qnocontact_btn": "Extend 8 h",
    "draft_qnocontact_card_t": "👑 Qoda alliance without contacts",
    "draft_qnocontact_card": "Season **{season}**: nobody can answer the Qoda question for [{tag}] (no Territory, Admiral or Vice Admiral role on Discord). Please sort out the roles - **Extend 8 h** gives more time.",
    "draft_log_qundo": "↩️ {user} took back the Qoda pass by deadline of [{tag}] - it is asked again.",
    "draft_log_qextend": "⏳ {user} extended the Qoda deadline for [{tag}] until {when}.",
    "draft_skip_qoda_confirm": "⚠️ This skips **[{tag}]** completely - no territories in this draft - and removes its Qoda claim. Continue?",
    "draft_skip_qoda_btn": "Skip and remove the claim",
    "draft_log_skip_qoda": "⏭️ {user} skipped Qoda alliance **[{tag}]** - no territories in this draft and no Qoda claim.",
    "draft_qoda_answer_pass": "↪️ **[{tag}]** passes on Qoda ({user}).",
    "draft_turn_title": "🗺️ [{tag}] - your turn (rank {rank})",
    "draft_turn_text": "Please pick **{count} territories** until {when} ({rel}). Click **Submit territories** and enter "
                       "the names or your territory.lol link - or let the bot suggest a selection (🤝 community or "
                       "⛏️ isogenite), you confirm it afterwards.",
    "draft_turn_reduced": "ℹ️ Only {count} territories are still possible for rank {rank} with the free territories.",
    "draft_turn_text_one": "Please pick **1 territory** until {when} ({rel}). Click **Submit territories** and enter "
                           "the name or your territory.lol link - or let the bot suggest a selection (🤝 community or "
                           "⛏️ isogenite), you confirm it afterwards.",
    "draft_turn_reduced_one": "ℹ️ Only 1 territory is still possible for rank {rank} with the free territories.",
    "draft_auto_title": "🗺️ [{tag}] - assigned automatically (rank {rank})",
    "draft_auto_text": "Only one valid selection was left: **{names}**. The bot assigned it directly, without a turn.",
    "draft_log_auto": "🤖 [{tag}] (rank {rank}) had only one valid selection left and got it automatically: {names}.",
    "draft_turn_qoda_a": "👑 Alliance A (rule 3.5.2): Qoda + Framtid **or** Duportas, then the rest.",
    "draft_turn_qoda_b": "👑 Alliance B (rule 3.5.3): Nujord + the remaining one of Framtid/Duportas, then the rest.",
    "draft_turn_qoda_first": "👑 You hold the Qoda claim alone and pick first - your pick must include Qoda "
                             "(claim = taking Qoda).",
    "draft_footer": "Season {season} · Rules in #territory · Map data: territory.lol",
    "draft_notice": "📢 {text}\n👉 {link}",
    "draft_btn_agree": "Agree", "draft_btn_amend_cancel": "Cancel (admins)",
    "draft_amend_title": "✏️ Proposed change to the draft",
    "draft_amend_title_pending": "✏️ Proposed change to the draft - waiting for agreement",
    "draft_amend_title_applied": "✅ Draft change applied",
    "draft_amend_title_failed": "⚠️ Draft change not applied",
    "draft_amend_title_cancelled": "🛑 Draft change cancelled",
    "draft_amend_text": "Applies once every alliance below has agreed - one Territory representative, Admiral or Vice "
                        "Admiral each, with **Agree**.",
    "draft_amend_field": "Agreement",
    "draft_amend_preview_hint": "Check the change. **Post for agreement** puts it in the draft channel and pings the "
                                "affected alliances; it applies once all of them agreed.",
    "draft_amend_none": "ℹ️ No territory draft is running - after the end use /draft correct.",
    "draft_amend_pending": "ℹ️ A change is already waiting for agreement: {link}",
    "draft_amend_not_picked": "[{tag}] has not picked yet - a change only touches confirmed picks.",
    "draft_amend_empty": "[{tag}] gives up all its territories and gets no new turn.",
    "draft_amend_empty_qoda": "[{tag}] is a Qoda alliance (rule 3.5) and gives up all its territories, Qoda "
                              "territories included. Consider cancelling and restarting the draft instead "
                              "(/draft cancel + /draft start).",
    "draft_amend_no_contact": "[{tag}] has nobody who can agree (no Territory, Admiral or Vice Admiral role) - the "
                              "change stays open until someone gets one of these roles or you cancel it.",
    "draft_amend_no_contact_err": "[{tag}] has nobody on Discord who can agree (no Territory, Admiral or Vice Admiral "
                                  "role) - check the territory.lol link.",
    "draft_amend_qoda_drop": "[{tag}] is a Qoda alliance (rule 3.5) and drops Qoda territory ({names}) mid draft.",
    "draft_amend_ask_senate": "Ask the Senate",
    "draft_restart_modal_title": "Ask the Senate: restart draft",
    "draft_restart_f_reason": "Reason",
    "draft_restart_f_reason_desc": "Added to the vote text (editable).",
    "draft_restart_f_mode": "Mode & quorum",
    "draft_restart_f_mode_desc": "Secret is recommended; choose whether the 51% quorum applies.",
    "draft_restart_opt_secret_q": "Secret · 51% quorum (default)",
    "draft_restart_opt_secret_noq": "Secret · no quorum",
    "draft_restart_opt_open_q": "Open · 51% quorum",
    "draft_restart_opt_open_noq": "Open · no quorum",
    "draft_restart_reason_qoda": "Alliance on Qoda rotation dropping Qoda mid draft",
    "draft_restart_reason_all": "Alliance on Qoda rotation dropping all territories mid draft",
    "draft_restart_default_title": "Restart Season {season} territory draft?",
    "draft_restart_default_text": "Should the Season {season} territory draft be cancelled and restarted?\n\nProposed changes:\n{changes}",
    "draft_restart_already": "ℹ️ A Senate restart vote is already running for this draft: {link}",
    "draft_restart_no_votes_cog": "⚠️ The voting module is not available.",
    "draft_restart_no_channel": "⚠️ The Senate voting channel is not configured (/setup channels).",
    "draft_restart_started": "✅ Change posted ({amend_link}) and Senate vote started ({vote_link}, ends {end}).",
    "draft_restart_vote_failed": "⚠️ The change was posted ({amend_link}), but the Senate vote could not start: {reason}",
    "draft_turn_restart_vote": "⚠️ A Senate vote on restarting this draft is currently running: {link}",
    "draft_log_restart_vote_started": "🏛️ {user} started Senate restart vote {id} ({link}): {reason}",
    "draft_ranking_dropped": "\n🧹 Removed dissolved alliances (stfc.pro ranking check): {tags}",
    "draft_ranking_excluded": "\n🚫 Excluded by the admins for this season (the reserve moves up): {tags}",
    "draft_ranking_renamed": "\n🏷️ Detected renamed alliances (kept via stfc.pro ID): {pairs}",
    "draft_log_snapshot_saved": "📸 Saved stfc.pro start snapshot for {n}/{total} alliances (Season {season}).",
    "draft_log_remind_too_late": "The reminder after {remind} hours (sheet setting) is not before the end of a turn "
                                 "({hours} hours, rule 4.3) - no reminders in this draft. Lower the sheet setting.",
    "draft_log_snapshot_missing": "⚠️ The stfc.pro start snapshot is incomplete: {n}/{total} alliances saved (Season {season}). The bot retries during its regular draft checks; until then dissolution/merge detection only covers the saved alliances.",
    "draft_log_snapshot_completed": "📸 stfc.pro start snapshot completed later: now {n}/{total} alliances (Season {season}).",
    "draft_log_back": "✅ Draft monitor: **[{tag}]** (rank {rank}) is back on stfc.pro ({obs} checks) - the earlier alert was cleared, nothing was changed.",
    "draft_log_back_after_action": "⚠️ Draft monitor: **[{tag}]** (rank {rank}) is back on stfc.pro after it was taken out of the draft. If that was a false alarm, use `/draft restore {tag}`.",
    "draft_restart_overruled": "⚠️ **Overruled** - the Senate voted to restart this draft. A new selection follows.",
    "draft_log_restart_yes": "🏛️ Senate voted **Yes** on restarting Season {season} ({id}) - cancelled and restarting automatically.",
    "draft_log_restart_no": "🏛️ Senate restart vote for Season {season} ({id}) did not pass - the draft continues.",
    "draft_log_restart_cancelled": "🏛️ Senate restart vote for Season {season} ({id}) was cancelled - the draft continues.",
    "draft_log_restart_obsolete": "ℹ️ Senate restart vote {id} for Season {season} was ignored because that draft was already cancelled or replaced.",
    "draft_log_cancel_disarmed_restart": "ℹ️ Pending Senate restart vote {id} for Season {season} was disarmed by /draft cancel (its result will not restart any newer draft).",
    "draft_log_restart_pruned": "🧹 Ranking check before restart removed dissolved alliances: {tags}",
    "draft_log_restart_waits_stfc": "⏳ The restart of Season {season} waits for stfc.pro (it does not answer) - the bot "
                                    "tries every 30 minutes until {until}, then it checks against the saved stfc.pro "
                                    "data.",
    "draft_log_restart_stfc_back": "✅ stfc.pro answers again - the restart of Season {season} goes on with fresh data.",
    "draft_log_restart_cache": "🗄️ stfc.pro did not answer for 2 hours - the restart of Season {season} checks the "
                               "ranking against the saved stfc.pro data from {when} ({age} h old). Merges cannot be "
                               "checked without fresh member lists; the draft monitor keeps watching.",
    "draft_log_restart_unchecked": "⚠️ stfc.pro did not answer for 2 hours and there is no saved stfc.pro data - the "
                                   "restart of Season {season} goes on without a stfc.pro check; the draft monitor "
                                   "keeps watching.",
    "draft_log_restart_renamed": "🏷️ Ranking check before restart kept renamed alliances (via stfc.pro ID): {pairs}",
    "draft_log_restart_qoda_warn": "⚠️ Season {season} was already finished before the Senate restart - please check Qoda History for an outdated row.",
    "draft_log_detect_dissolved": "⚠️ Draft monitor: **[{tag}]** (rank {rank}) has been missing on stfc.pro for {hours} h ({obs} checks) - no automatic draft change was made.",
    "draft_log_detect_merge": "🔀 Draft monitor: possible merge detected - **{pct}%** of **[{src}]** (rank {src_rank}) start members are now in **[{dst}]** (rank {dst_rank}) - no automatic draft change was made.",
    "draft_log_detect_merge_new": "🔀 Draft monitor: possible merge into new alliance **[{target}]** detected ({sources}) - no automatic draft change was made.",
    "draft_amend_reason_dissolved": "an alliance dissolved and the map changed",
    "draft_amend_reason_excluded": "an alliance was excluded and the map changed",
    "draft_excluded_skipped": "🚫 **[{tag}]** (rank {rank}) is excluded from this draft by the admins - its place drops out and everyone below moves up one place.",
    "draft_excluded_freed": "🚫 **[{tag}]** (rank {rank}) is excluded from this draft by the admins - its territories ({names}) are free again and everyone below moves up one place.",
    "draft_log_excluded_drop": "🚫 Excluded **[{tag}]** (rank {rank}, previous status: {prev}); everyone below moved up one place. `/draft exclude {tag} undo:True` takes it back while nobody who moved up has picked.",
    "draft_qlost_why_excluded": "excluded by the admins",
    "draft_log_excluded_listed": "🚫 **[{tag}]** is excluded for season {season} - reason: {reason} ({source}, {user}).",
    "draft_log_excluded_in_draft": "It was taken out of the running draft like a dissolved alliance.",
    "draft_log_exclude_undone": "↩️ Exclusion of **[{tag}]** taken back - {user} (reason was: {reason}).",
    "draft_exclude_undo_none": "ℹ️ **[{tag}]** is not excluded.",
    "draft_exclude_undo_done": "✅ **[{tag}]** is no longer excluded.",
    "draft_exclude_no_season": "ℹ️ No draft is planned or running - there is nothing to exclude **[{tag}]** from.",
    "draft_exclude_done": "✅ **[{tag}]** is excluded for season {season} - the start skips it and the reserve moves up.",
    "draft_exclude_done_draft": "✅ **[{tag}]** is excluded for season {season} and was taken out of the running draft.",
    "draft_exclude_already": "ℹ️ **[{tag}]** is already excluded for season {season}.",
    "draft_exclude_need_reason": "Please give a reason - it is logged.",
    "draft_exclude_confirm": "⚠️ **[{tag}]** is in the running draft. Excluding works like a dissolution: its place drops out, picked territories become free and everyone below moves up. Exclude now?",
    "draft_tnocontact_btn": "Extend 8 h",
    "draft_tnocontact_card_t": "Alliance on turn has no contact",
    "draft_tnocontact_card": "**[{tag}]** is on turn, but after the leadership change nobody may pick for it any more (no Territory role, Admiral or Vice Admiral). Nothing happens automatically - extend the turn by {hours} h if needed.",
    "draft_tnocontact_stale": "ℹ️ This turn is over or the draft is paused - nothing extended.",
    "draft_log_tnocontact_extend": "⏳ Turn of [{tag}] extended to {when} (no contact) - {user}.",
    "draft_log_qoda_lost_manual": "⚠️ Qoda alliance **[{tag}]** ({reason}) - automatic change skipped until admins decide how to handle Qoda rotation.",
    "draft_dissolved_skipped": "💨 **[{tag}]** (rank {rank}) dissolved on stfc.pro - its place drops out and everyone below moves up one place.",
    "draft_dissolved_freed": "💨 **[{tag}]** (rank {rank}) dissolved on stfc.pro - its territories ({names}) are free again and everyone below moves up one place.",
    "draft_dropped_counts": "New territory numbers (only for alliances that have not picked yet): {counts}",
    "draft_turn_count_changed": "ℹ️ A place above you dropped out - you now pick up to {count} territories. Your deadline stays.",
    "draft_turn_qoda_missed": "⏰ Missed deadline - you now pick up to {count} territories and have {hours} more "
                              "hours. If you miss again, you move down another rank.",
    "draft_turn_now_solo": "👑 [{tag}] dropped out - you now hold the Qoda claim alone and your pick must include Qoda.",
    "draft_qlost_a": "👑 Qoda Alliance A **[{tag}]** is gone (dissolved or merged) - it counts as pass and leaves the turn order. The rules for this case apply right away; the admins have been informed.",
    "draft_qlost_b": "👑 Qoda Alliance B **[{tag}]** is gone (dissolved or merged) - it counts as pass and leaves the turn order. The rules for this case apply right away; the admins have been informed.",
    "draft_qlost_repick": "🔁 The territories of **[{tag}]** are free again - [{tag}] picks again next (it holds the Qoda claim alone and must take Qoda).",
    "draft_qlost_card_t": "👑 Qoda alliance dropped out",
    "draft_qlost_card": "Season **{season}**: Qoda Alliance {side} **[{tag}]** {why}. The rules were applied right away (rules 4.2 and 3.4.4): it counts as pass and leaves the turn order.\n\n**Ask Senate** starts a restart vote (Yes = restart, No = go on without it). **Restart Draft** restarts now. **Make a note** keeps the result as it is.",
    "draft_qlost_card_check": "⚠️ [{other}] got Qoda in place of Nujord, but its new set is no longer connected or has no T1. **[{other}] picks again** frees its set and makes it pick next.",
    "draft_qlost_why_dissolved": "dissolved",
    "draft_qlost_why_merged": "merged into another alliance",
    "draft_qlost_btn_repick": "[{tag}] picks again",
    "draft_qlost_btn_senate24": "Ask Senate (24h vote)",
    "draft_qlost_btn_senate48": "Ask Senate (48h vote)",
    "draft_qlost_btn_restart": "Restart Draft",
    "draft_qlost_btn_note": "Make a note",
    "draft_log_qlost_note": "📝 {user}: Qoda alliance [{tag}] dropped out - the result stays as it is.",
    "draft_log_qlost_restart": "🔄 {user} restarts the draft after Qoda alliance [{tag}] dropped out.",
    "draft_log_qlost_vote_failed": "⚠️ {user}: the restart vote did not start: {reason}",
    "draft_log_qlost_repick": "🔁 {user}: [{tag}] picks again (its set was freed).",
    "draft_qlost_vote_title": "Restart the territory draft of season {season}?",
    "draft_qlost_vote_text": "Qoda Alliance {side} [{tag}] {why} during the draft. The rules were applied right away. Yes = restart the draft, No = go on without the alliance.",
    "draft_restart_ref_admin": "admin restart",
    "draft_restore_moved_picked": "⚠️ Cannot restore **[{tag}]** - alliances that moved up have picked since: {tags}. Decide by hand (`/draft amend`, a restart vote, or leave it as it is).",
    "draft_amend_recheck_short": "the ranking changed since the preview and the change now leaves later alliances short",
    "draft_amend_recheck_qoda": "the ranking changed since the preview and the change now drops Qoda territory",
    "draft_log_dissolved_applied": "💨 Auto-dissolved **[{tag}]** (rank {rank}, previous status: {prev}). Use `/draft restore {tag}` if this was a false alarm.",
    "draft_log_dissolved_drop": "💨 Auto-dissolved **[{tag}]** (rank {rank}, previous status: {prev}); everyone below moved up one place. Use `/draft restore {tag}` if this was a false alarm (only while nobody who moved up has picked).",
    "draft_log_merged_drop": "🔀 Auto-merged **[{tag}]** (rank {rank}, previous status: {prev}) into **[{into}]**; [{into}] holds the higher place, everyone below moved up one place.",
    "draft_merged_freed": "🔀 **[{tag}]** merged into **[{into}]** - [{tag}]'s territories ({names}) are free again. [{into}] keeps the higher of the two places; everyone below moves up one place.",
    "draft_merged_skipped": "🔀 **[{tag}]** merged into **[{into}]** - [{into}] keeps the higher of the two places; everyone below moves up one place.",
    "draft_log_merge_unverified": "🆕 **[{new}]** (from [{x}] + [{y}]) is not verified yet - until it is, the Territory representatives, Admirals and Vice Admirals of [{x}] and [{y}] may pick for it. Please verify [{new}].",
    "draft_merge_choice_paused": "⏸️ The draft is paused - this choice waits until it goes on.",
    "draft_merge_choice_no_qoda": "🔒 [{keep}] holds the Qoda claim - [{drop}]'s set has no Qoda, so only [{keep}]'s own set is possible (rule 3.4.4).",
    "draft_restore_not_running": "ℹ️ A draft must be running or paused to restore a dissolved or excluded alliance.",
    "draft_restore_not_found": "⚠️ No dissolved or merged alliance **[{tag}]** found in the current draft.",
    "draft_restore_conflict": "⚠️ Cannot restore **[{tag}]** automatically - these territories were already claimed by others: **{names}**. Use `/draft amend` instead.",
    "draft_restore_done": "✅ Restored **[{tag}]** (rank {rank}) to `{status}`.",
    "draft_log_restored": "↩️ {user} restored **[{tag}]** (rank {rank}, status `{status}`).",
    "draft_amend_reason_merged": "an alliance merged and the map changed",
    "draft_merge_btn_keep": "Keep [{tag}]'s territories",
    "draft_merge_choice_title": "🔀 Merge detected: [{drop}] → [{keep}]",
    "draft_merge_choice_text": "Both alliances already picked territories. Leadership of **[{keep}]** (Admiral / Territory) must choose which set to keep before {when} ({rel}). Without an answer, **[{keep}]** keeps its own territories and **[{drop}]**'s become free.\n\n**[{keep}]:** {keep_names}\n**[{drop}]:** {drop_names}",
    "draft_merge_choice_closed": "ℹ️ This merge choice is already closed.",
    "draft_merge_choice_not_yours": "🔒 Only the leadership/Territory contacts of [{tag}] can decide.",
    "draft_merge_choice_done": "✅ Decision recorded: **[{keep}]** keeps **{names}**.",
    "draft_merge_freed": "🔀 **[{drop}]** merged into **[{keep}]** - [{drop}]'s territories ({names}) are free again.",
    "draft_merge_skipped": "🔀 **[{drop}]** merged into **[{keep}]** - [{drop}]'s slot was removed.",
    "draft_merge_resolved_a": "🔀 Merge **[{drop}] → [{keep}]**: **[{keep}]** kept its own territories; [{drop}]'s territories ({freed}) are free again.",
    "draft_merge_resolved_b": "🔀 Merge **[{drop}] → [{keep}]**: **[{keep}]** switched to [{drop}]'s territories ({kept}); [{keep}]'s previous territories ({freed}) are free again.",
    "draft_merge_resolved_timeout": "⏰ Merge **[{drop}] → [{keep}]** (24 h timeout): **[{keep}]** keeps its own territories; [{drop}]'s territories ({freed}) are free again.",
    "draft_merge_resolved_qoda_timeout": "⏰ Merge **[{drop}] → [{keep}]** (no answer in time): **[{keep}]** keeps the set with Qoda ({kept}); its previous territories ({freed}) are free again.",
    "draft_merge_choice_qoda_text": "Both Qoda holders already picked territories. Leadership of **[{keep}]** (Admiral / Territory) must choose which set to keep before {when} ({rel}): its own set or **[{drop}]**'s set with Qoda. The other set becomes free. Without an answer, **[{keep}]** keeps the set with Qoda. The territory selection is paused until then.\n\n**[{keep}]:** {keep_names}\n**[{drop}]:** {drop_names}",
    "draft_log_merged_applied": "🔀 Auto-merged **[{drop}]** (rank {drop_rank}) into **[{keep}]** (rank {keep_rank}): {outcome}.",
    "draft_amend_isolates": "This change leaves **{names}** without a free neighbour - later alliances can only get "
                            "**1 territory** there. It is not against the rules, but you have to confirm it with "
                            "**Post anyway**.",
    "draft_amend_isolates_card": "Leaves **{names}** without a free neighbour - later alliances can only get 1 "
                                 "territory there.",
    "draft_amend_isolates_new": "⚠️ The map has changed since the preview - this change now leaves **{names}** "
                                "without a free neighbour. Run /draft amend again to check and confirm it.",
    "draft_amend_short_warning": "With this change the remaining alliances can no longer all get their full number of "
                                 "territories - at least one of them will get fewer.",
    "draft_amend_short_card": "With this change the remaining alliances can no longer all get their full number of "
                              "territories.",
    "draft_amend_post_failed": "⚠️ Could not post the change for agreement - it was cancelled so you can try again.",
    "draft_amend_auto_cancelled": "🛑 Closed automatically: {reason}.",
    "draft_amend_reason_finish": "the draft finished",
    "draft_amend_reason_cancel": "the draft was cancelled",
    "draft_amend_reason_undo": "the last pick was undone",
    "draft_amend_posted": "✅ Posted for agreement: {link}",
    "draft_amend_not_yours": "🔒 Only a Territory representative, Admiral or Vice Admiral of an affected alliance can "
                             "agree.",
    "draft_amend_agreed": "✅ Agreed for [{tag}].",
    "draft_amend_already": "ℹ️ [{tag}] has already agreed.",
    "draft_amend_closed": "ℹ️ This change is closed.",
    "draft_amend_admins": "🔒 Only admins can cancel a change.",
    "draft_amend_cancel_done": "✅ Change cancelled.",
    "draft_amend_cancelled": "🛑 Cancelled by {user}.",
    "draft_amend_invalid": "⚠️ No longer possible - the draft changed in the meantime: {errors}",
    "draft_log_amend_posted": "✏️ {user} proposed a draft change: {changes}",
    "draft_log_amend_applied": "✅ Draft change #{id} applied after all affected alliances agreed: {changes}",
    "draft_log_amend_failed": "⚠️ Draft change could not be applied: {errors}",
    "draft_log_amend_cancelled": "🛑 Draft change #{id} cancelled by {user}.",
    "draft_log_amend_post_failed": "⚠️ Draft change #{id} could not be posted and was cancelled automatically.",
    "draft_log_amend_orphan": "⚠️ Draft change #{id} had no message after restart and was cancelled automatically.",
    "draft_log_amend_auto_cancelled": "🛑 Draft change #{id} closed automatically ({reason}).",
    "draft_bad_link": "⚠️ This territory.lol link cannot be read - please copy it again from the address bar.",
    "draft_link_which": "⚠️ The link does not show which territories are yours - name the alliance [{tag}] on the "
                        "map or write the names instead.",
    "terr_did_you_mean": "{part} (did you mean {name}?)",
    "draft_unknown": "⚠️ Unknown territories: {names}",
    "draft_invalid": "Your selection: {names}\n{errors}",
    # Prüfregeln der Gebietswahl (territory.validate/hints) - in der Sprache des Mitglieds (Paket 1.2)
    "terr_count": "You need exactly {count} territories (you named {n}).",
    "terr_count_range": "Choose 1 to {count} territories (you named {n}).",
    "terr_taken": "Already taken: {names}.",
    "terr_tutorial": "{names} cannot be chosen (tutorial zone).",
    "terr_need_t1": "Your selection needs at least one Tier 1 territory.",
    "terr_connected": "Your territories must be connected to each other.",
    "terr_qoda_a": "Alliance A (rule 3.5.2): take Qoda and exactly one of Framtid or Duportas.",
    "terr_qoda_solo": "You hold the Qoda claim alone (rule 3.4.4): your pick must include Qoda.",
    "terr_nujord_reserved": "{nujord} is reserved for Alliance B (rule 3.5.3).",
    "terr_qoda_b": "Alliance B (rule 3.5.3): take {nujord} and {rest}.",
    "terr_qoda_b_any": "Alliance B (rule 3.5.3): take {nujord} and the remaining one of Framtid/Duportas.",
    "terr_isolated_more": "Rule 4.2: {names} would be left without a free neighbour - other selections of the same "
                          "size leave only {n}. Please choose one of them (only what cannot be avoided).",
    "terr_isolated": "Rule 4.2: {names} would be left isolated - nobody could claim it.",
    "terr_isolated_t1": "Rule 4.2: {names} would be left without a free neighbour - later alliances could only take "
                        "it on its own.",
    "terr_hint_only_with": "{name} can then only be claimed together with {other}.",
    "draft_preview_title": "[{tag}] - please check and confirm", "draft_preview_text": "**{names}**",
    "draft_hints": "Good to know",
    "draft_isolates_title": "⚠️ Please confirm on purpose",
    "draft_isolates_warning": "This leaves **{names}** without a free neighbour - later alliances can only get "
                              "**1 territory** there, which is bad for them. It is not against the rules, but you have "
                              "to confirm it with **Confirm anyway** (this is logged).",
    "draft_turn_full_breaks_42": "ℹ️ This number is only possible if a territory is left that nobody can claim "
                                 "(rule 4.2). You can take fewer territories, or pick this number - the bot asks "
                                 "you to confirm.",
    "draft_log_full_breaks_42": "ℹ️ [{tag}] (rank {rank}): this number is only possible against rule 4.2 - "
                                "allowed with warning (no help card yet).",
    "draft_turn_unavoidable": "ℹ️ Every possible selection now leaves a territory nobody can claim (rule 4.2 can "
                              "no longer be met). You can still pick - the bot asks you to confirm.",
    "draft_stranded_warning": "No selection is possible without this: **{names}** can then not be claimed by anyone "
                              "(rule 4.2 can no longer be met) and stays free. Confirm with **Confirm anyway** (this "
                              "is logged).",
    "draft_isolates_public": "⚠️ Leaves **{names}** isolated - confirmed on purpose.",
    "draft_log_isolates": "[{tag}] confirmed a selection that leaves {names} isolated ({user}).",
    "draft_recheck": "⚠️ The situation has changed - please submit again.",
    "draft_short_title": "⚠️ Not everyone gets their full number",
    "draft_short_warning": "With this pick the alliances after you can no longer all get their full number of "
                           "territories - at least one of them will get fewer. You can still take it, but you have to "
                           "confirm twice.",
    "draft_fewer_title": "📉 Fewer territories",
    "draft_fewer_warning": "You chose **{n}** of your **{count}** territories. The others stay free for the alliances after you (each within its own number).",
    "draft_fewer_sure": "⚠️ **Are you sure?** You take only {n} of your {count} territories.",
    "draft_fewer_really": "⚠️ **Really?** Only the admins can undo a confirmed pick.",
    "draft_turn_fewer": "You may also take fewer (at least {min}) - the bot then asks twice.",
    "draft_short_sure": "⚠️ **Are you sure?** With this pick at least one alliance after you gets fewer territories.",
    "draft_short_really": "⚠️ **Really?** Only the admins can undo a confirmed pick.",
    "draft_short_public": "⚠️ Since this pick not every following alliance can get its full number of territories - "
                          "confirmed twice on purpose.",
    "vote_reminder_stuck_t": "Vote Reminder Not Deleted",
    "vote_reminder_stuck": "{n} reminder message(s) of vote #{id} could not be deleted for a day (missing permission or "
                           "channel gone). The bot stops trying - please delete them by hand if they are still there.",
    "rank_log_frozen": "📊 Ranking for season **{season}** frozen ({source}, by {user}): {n} alliances with an RoE forum "
                       "(reserve up to rank 25). Season start {day}.",
    "rank_log_values": "Frozen rule values: territories per rank {bands} · rule 4.2 minimum tier {tier} · {hours} hours per turn.",
    "rank_log_qoda": "Qoda proposal: A [{a}] · B [{b}].",
    "rank_log_hand_partly": "The Qoda choice set by hand only partly fits: [{gone}] is out of the top, [{stay}] stays; "
                            "proposal for the second role: [{other}]. Admins can change it on the card until {until} - "
                            "without an answer the proposal applies; a start in this time waits for the card.",
    "rank_card_partly": "⚠️ [{gone}] (set by hand) is no longer in the top - [{stay}] stays, the bot proposes "
                        "[{other}] for the second role. **Change Qoda** until {until} (submit the form unchanged to "
                        "confirm). Without an answer the proposal applies; a start before that waits for this card.",
    "rank_log_start_waits_qoda": "⏳ Season **{season}**: the start waits for the card **Change Qoda** - at the "
                                 "latest until {until}.",
    "rank_log_qoda_history_wait": "⚠️ Season **{season}**: the Qoda History still cannot be read, so the Qoda proposal "
                                  "(A [{a}] · B [{b}]) ignores the rotation. The start waits until an admin confirms "
                                  "Qoda on the card **Change Qoda** (submit it unchanged to confirm), at the latest "
                                  "until {until}; without an answer the proposal applies.",
    "rank_log_qoda_history_back": "ℹ️ Season **{season}**: the Qoda History can be read again - the proposal now "
                                  "follows the rotation: A [{a}] · B [{b}].",
    "rank_card_history_wait": "⚠️ The Qoda History could not be read - this proposal ignores the rotation (3.1.1). "
                              "**Change Qoda** until {until} (submit the form unchanged to confirm). Without an answer "
                              "the proposal applies; the start waits for this card.",
    "rank_public_title": "📋 Ranking - Season {season}",
    "rank_public_qoda": "Proposal: Alliance A **[{a}]** · Alliance B **[{b}]** (rule 3).",
    "rank_public_note": "Snapshot of the rankings from stfc.pro, {when} (rule 2.2.2). The territory selection starts "
                        "{start}; alliances that are gone by then are left out and the next ones move up.",
    "rank_public_source": "Retrieved {when} · Source: [stfc.pro](<https://stfc.pro/servers/401>) · alliances that "
                          "follow the RoE · **Srv** = rank among all alliances on server 401 · B = billion · "
                          "**TT** = territories",
    "rank_public_saved": "From the saved stfc.pro data of {when} (stfc.pro was not reachable, so no screenshot) · "
                         "**Srv** = rank among all alliances on server 401 · B = billion · **TT** = territories",
    "rank_public_shot": "The screenshot shows the top 25 of the full server ranking on stfc.pro.",
    "rank_table_alliance": "Alliance",
    "rank_table_power": "Power",
    "draft_ranking_link": "Ranking with the stfc.pro screenshot from the freeze (rule 2.2.2): {link}",
    "draft_ranking_pending": "RoE pending: {tags}",
    "rank_log_shot_failed": "📸 No stfc.pro screenshot ({reason}) - the public ranking is posted without it.",
    "draft_log_partial_page": "⚠️ Season **{season}**: stfc.pro showed only {seen} of {total} alliances of the ranking "
                              "and nobody checks this again (start unchecked or saved data) - so nobody was left out. "
                              "Not found: {tags}. Please check by hand and use /draft amend if needed.",
    "draft_dup_confirm": "⚠️ Really start despite the tag conflict? Pings, rights and picks follow the tag - the wrong "
                         "alliance could act. Click **Yes, start anyway** to start.",
    "rank_log_qoda_wait_over": "ℹ️ Season **{season}**: no answer on the card **Change Qoda** - the proposal "
                               "applies (A [{a}], B [{b}]).",
    "rank_log_qoda_wait_over_nocard": "⚠️ Season **{season}**: the card **Change Qoda** could not be posted before its "
                                      "deadline - the proposal applies (A [{a}], B [{b}]). Use /draft cancel if that "
                                      "is wrong.",
    "rank_card_wait_hint": "⏳ A Qoda alliance set by hand left the top. **Change Qoda** until {until} (submit the "
                           "form unchanged to confirm). Without an answer the proposal applies; the start waits for "
                           "this card.",
    "rank_log_hand_dropped": "The Qoda choice set by hand no longer fits (one of them is out of the top) - the proposal applies again.",
    "rank_log_missing_rosters": "Member lists missing for {tags} - the daily check fetches them again while the "
                                "alliance exists.",
    "rank_log_short": "⚠️ Only {n} alliances in the ranking, the bands have {want} places - please check the RoE "
                      "forums (`/draft ranking` freezes it again).",
    "rank_log_late": "Note: ranking taken later than 14 days before season start (rule 2.2.2).",
    "rank_source_auto": "on schedule", "rank_source_late": "taken when planning", "rank_source_manual": "/draft ranking",
    "rank_source_sheet": "from the sheet", "rank_source_cache": "from saved stfc.pro data",
    "rank_source_cache_auto": "automatically from saved stfc.pro data (no admin answer)",
    "rules_first_run_next": "Version {version} of the territory rules was found on the first check.",
    "rank_locked": "The selection for season **{season}** has already started - its ranking can no longer be replaced "
                   "(emergency exit for a restart: `/draft ranking force:True`).",
    "rank_done": "✅ Ranking for season **{season}** frozen again ({n} alliances):",
    "rank_need_start": "No season is planned yet - please give the season start (`season_start`).",
    "rank_lead_days": "The setting \"draft_lead_days\" must be between 1 and 13 days (the ranking is taken 14 days "
                      "before the season start).",
    "rank_force_confirm1": "⚠️ **Emergency exit:** the territory selection of season **{season}** has already "
                           "started. Freeze the ranking again from stfc.pro now? The running selection is NOT "
                           "changed - the new ranking only applies to a restart (Senate/admins) or cancel + start. "
                           "(Step 1 of 2)",
    "rank_force_confirm2": "⚠️ **Really?** Use this only when the frozen ranking is proven wrong. The old ranking is "
                           "replaced and all admins are pinged. (Step 2 of 2)",
    "rank_forced_done": "✅ Season {season}: ranking frozen again ({n} alliances) - it applies to the next restart:",
    "rank_log_forced": "🚨 {user} used the emergency exit **/draft ranking force** for season **{season}**: the "
                       "ranking was frozen again after the start. The running selection is unchanged; the new ranking "
                       "applies to a restart (Senate/admins) or cancel + start.",
    "rank_source_forced": "forced after the start (emergency exit)",
    "rank_season_past": "This season start is already over and there is no frozen ranking of that season - "
                        "nothing to start.",
    "rank_late_confirm1": "⚠️ Season **{season}** already started on {start}. Start the territory selection late "
                          "with the frozen ranking of this season (taken {taken})? Rule 1.3.4 is not met. (Step 1 of 2)",
    "rank_late_confirm2": "⚠️ **Really?** The selection then runs during the season. Next, the admin card "
                          "**Start now (late)** is posted in the admin channel - the selection starts only with a click "
                          "there (with the usual checks). (Step 2 of 2)",
    "rank_late_planned": "✅ Late start prepared - click **Start now (late)** on the card in the admin channel.",
    "rank_log_late_planned": "⚠️ {user} prepared a late territory selection of season **{season}** after the season "
                             "start ({start}) with the frozen ranking taken {taken} - waits for **Start now (late)**.",
    "rank_name_taken": "Season **{season}** already has a ranking - please choose another name.",
    "rank_plan": "**Season {season}** starts {start}.\n📊 {ranking}\n🗺️ Territory selection starts {draft} "
                 "({days} days before, rule 1.3.4).\nNothing is created until you click \"Plan\".",
    "rank_plan_ranking": "Ranking from stfc.pro: {when} (14 days before, rule 2.2.2).",
    "rank_plan_frozen": "Ranking already frozen: {when}.",
    "rank_btn_plan": "Plan", "rank_btn_name": "Season name", "rank_btn_sheet": "Use sheet ranking",
    "rank_planned": "✅ Planned. The territory selection starts {draft}.",
    "rank_log_planned": "🗓️ Season **{season}** planned by {user}: season start {start} · ranking {ranking} · "
                        "territory selection {draft}.",
    "rank_sheet_is_draft": "stfc.pro cannot be reached and the sheet still shows picks or a status from a selection - "
                           "it cannot be used as the ranking. Please try again later.",
    "rank_sheet_offer": "⚠️ stfc.pro cannot be reached. Use the ranking from the sheet for season **{season}** "
                        "instead? Please check it:",
    "rank_sheet_choice": "📄 The sheet already holds a ranking (for example the one the bot took on the ranking day). "
                         "Use it for season **{season}**, or take a new ranking from stfc.pro now? Please check it:",
    "rank_btn_new_now": "New ranking now",
    "rank_gone": "This ranking no longer exists or was replaced.",
    "rank_sheet_taken": "✅ Ranking taken from the sheet. Run /draft start again to continue.",
    "rank_log_sheet": "📄 Ranking for season **{season}** taken from the sheet by {user} ({n} alliances) because "
                      "stfc.pro could not be reached. No member lists were saved.",
    "rank_log_delayed": "⚠️ Ranking for season **{season}** still not taken: stfc.pro has not answered for {hours} h. "
                        "Next try {when}; the territory selection start moves by the same time.",
    "rank_log_delayed_empty": "⚠️ Ranking for season **{season}** still not taken for {hours} h: stfc.pro answers, "
                              "but none of its alliances matches a forum in the RoE category (forum names changed?). "
                              "Next try {when}; the territory selection start moves by the same time.",
    "rank_log_old_plan": "The planned selection for season **{season}** was made in the old way and was cancelled. "
                         "Please plan it again with /draft start (only the season start is needed now).",
    "rank_log_old_ranking_at": "The old ranking time {when} no longer applies - the ranking is now taken automatically "
                               "14 days before the season start.",
    "rank_log_old_ranking_kept": "The ranking time {when} from the old command is kept: the ranking for season "
                                 "**{season}** (season start {start}) is taken then. Please plan the territory "
                                 "selection with `/draft start season_start:{date}` - the ranking stays as it is.",
    "rank_cache_card_t": "Ranking Delayed - Use Saved Data?",
    "rank_cache_card": "⚠️ The ranking for season **{season}** is {hours} h late: stfc.pro does not answer. The bot "
                       "keeps trying every hour, and the territory selection start moves by the same time (rule "
                       "1.3.4). The bot has a saved stfc.pro ranking from {when}. Use it now, or keep waiting?",
    "rank_btn_cache_use": "Use saved data ({when})", "rank_btn_cache_wait": "Keep waiting",
    "rank_cache_used": "🗄️ Ranking taken from the saved stfc.pro data from {when}.",
    "rank_cache_waiting": "⏳ Keep waiting - the bot tries again every hour (asks again after 24 h).",
    "rank_cache_card_auto": "Without an answer, the bot takes the saved data itself at {auto} and starts the territory "
                            "selection then, without a fresh stfc.pro check.",
    "rank_cache_waiting_auto": "Without an answer to the next card, it takes the saved data itself at {auto}.",
    "rank_cache_auto_used": "🗄️ No answer - the bot took the saved stfc.pro data from {when} itself at the planned start.",
    "rank_log_cache_auto": "🗄️ No admin answered: the ranking for season **{season}** was taken automatically from the "
                           "saved stfc.pro data from {when} ({age} h old). stfc.pro has not answered for {hours} h. "
                           "{start}",
    "rank_cache_auto_start": "The territory selection starts now without a fresh stfc.pro check (if stfc.pro answers "
                             "at the start, it still compares).",
    "rank_cache_auto_nostart": "No territory selection is planned for this season yet - plan it with `/draft start`.",
    "rank_cache_gone": "The saved data could not be used - the bot keeps trying.",
    "rank_log_cache": "🗄️ Ranking for season **{season}** taken by {user} from the saved stfc.pro data from {when} "
                      "(stfc.pro did not answer for more than 24 h). Member lists are fetched at the start.",
    "rank_log_cache_wait": "⏳ {user} chose to keep waiting for stfc.pro (ranking of season **{season}**).",
    "rank_log_start_waits": "⚠️ The territory selection for season **{season}** is due, but its ranking is not frozen "
                            "yet. Next try {when}.",
    "rank_plan_moved": "⚠️ The ranking of this season was frozen for the season start {old}. Keep it, or take a new "
                       "ranking for the new date?",
    "rank_plan_values": "With the new season start these rule values apply (taken over with \"Keep ranking\"):\n{lines}",
    "rank_btn_keep": "Keep ranking", "rank_btn_new": "New ranking", "rank_btn_qoda": "Change Qoda",
    "rank_moved_keep": "ranking kept", "rank_moved_new": "new ranking",
    "rank_log_moved": "🗓️ Season start of **{season}** moved by {user}: {old} → {start} ({what}).",
    "rank_card_t": "Qoda for the Next Season",
    "rank_card": "👑 **Season {season}** - Qoda: A [{a}] · B [{b}]\n{state}\nAdmins can change it with the button until "
                 "the territory selection starts (only alliances in the top {top}; both fields empty = no Qoda phase).",
    "rank_card_proposal": "Proposal from the rotation (rule 3).",
    "rank_card_hand": "Set by hand ({user}).",
    "rank_card_replaced": "Closed - the ranking was taken again (a new card follows).",
    "rank_card_superseded": "Closed - a newer card with the current state follows.",
    "rank_other_start": "ℹ️ Season {season} already has a frozen ranking for the season start {start}. To move the "
                        "season start use `/draft start` with the new date.",
    "rank_plan_ran_before": "⚠️ A territory selection for this season has already started once. Only plan again if "
                            "that is really intended (a restart keeps the ranking).",
    "rank_early_confirm": "⚠️ The ranking of season **{season}** is planned for {when}. Taking it now is {days} day(s) "
                          "early (rule 2.2.2) and the planned ranking is dropped. Continue?",
    "rank_log_early": "⚠️ {user} took the ranking of season {season} early - it was planned for {when} (rule 2.2.2).",
    "rank_log_values_synced": "🔁 Season {season}: rule values changed after the ranking - the frozen values now "
                              "follow them (ranking and Qoda stay):\n{lines}",
    "rank_monitor_back": "ℹ️ Season {season}: {tags} is back on stfc.pro - the start will not skip it after all.",
    "rank_card_started": "Closed - the territory selection has started.",
    "rank_card_closed": "This card is closed.",
    "rank_qoda_not_top": "⚠️ [{tag}] is not in the top {top} of the frozen ranking.",
    "rank_qoda_no_id": "⚠️ This alliance has no stfc.pro ID in the ranking - it cannot be set as Qoda here.",
    "rank_log_qoda_hand": "👑 Qoda for season **{season}** set by {user}: A [{a}] · B [{b}].",
    "rank_log_monitor": "🔎 Check before the territory selection of season **{season}** (starts {start}):",
    "rank_monitor_gone": "• [{tag}] is no longer listed on stfc.pro.",
    "rank_monitor_merge": "• [{src}] seems to have merged into [{dst}] ({pct} % of its members).",
    "rank_monitor_merge_new": "• {src} seem to have merged into the new alliance [{dst}]. At the start the bot stops "
                              "and asks you on a card: [{dst}] gets the higher place, or both leave the ranking; "
                              "without an answer by the deadline on the card [{dst}] gets the higher place.",
    "rank_monitor_keep_hint": "If an alliance should stay in the ranking despite the merge, use its button below "
                              "(until the start).",
    "rank_btn_merge_keep": "Keep [{tag}] in the ranking",
    "rank_merge_keep_done": "✅ [{tag}] stays in the ranking - the start does not apply this merge. Click again to undo.",
    "rank_merge_keep_undone": "↩️ The merge of [{tag}] applies again at the start.",
    "rank_log_merge_keep": "🔀 {user}: [{tag}] stays in the ranking of season **{season}** despite the detected merge "
                           "(the start does not apply this merge).",
    "rank_log_merge_keep_undo": "🔀 {user}: the detected merge of [{tag}] applies again at the start of season "
                                "**{season}**.",
    "rank_log_merge_kept_start": "🔀 Start of season **{season}**: kept in the ranking despite a merge (admin "
                                 "decision): {pairs}.",
    "rank_dup_t": "Same Tag on Two Alliances - Start Stopped",
    "rank_dup_card": "⚠️ Season **{season}**: a tag of the ranking is now used on stfc.pro by another alliance. Pings, "
                     "rights and picks follow the tag, so the wrong alliance could act. The territory selection does "
                     "not start before you decide:\n{lines}\nApply the rename (only if the Admiral stayed the same), "
                     "or start anyway.",
    "rank_dup_line": "• [{tag}]: our alliance (stfc.pro ID {sid}) is now called [{now}]; [{tag}] belongs to another "
                     "alliance (ID {other}).",
    "rank_btn_dup_start": "Start anyway",
    "rank_log_merge_choices_reset": "ℹ️ Earlier admin decisions on merges (keep [Y] in the ranking, new alliance "
                                    "Z) were made for the old ranking and no longer apply.",
    "rank_log_qoda_history_unreadable": "⚠️ The Qoda History sheet could not be read - the Qoda proposal above "
                                        "ignores the rotation (rule 3.1.1). Please check A/B on the card and change "
                                        "or confirm them - until then the start waits for the card.",
    "rank_card_history_unreadable": "⚠️ The Qoda History could not be read - this proposal ignores the rotation "
                                    "(3.1.1). Check it and change it if needed - unless you confirm it here, the start "
                                    "waits for this card.",
    "draft_ranking_dup": "\n⚠️ Tag conflict - a tag below is now used on stfc.pro by another alliance; pings, rights "
                         "and picks follow the tag:\n{lines}\nApply the rename first (buttons below, only if the Admiral "
                         "stayed the same) - or start anyway.",
    "draft_rename_changed_preview": "⚠️ A rename was applied while this preview was open - please run `/draft start` "
                                    "again.",
    "draft_log_restart_dup": "⚠️ Season **{season}** restarted, but a tag of the ranking is now used on stfc.pro by "
                             "another alliance - pings, rights and picks follow the tag:\n{lines}\nThe restart does not "
                             "stop for this. Apply the rename now with the buttons below (only if the Admiral stayed "
                             "the same).",
    "draft_log_restart_merge_new": "⚠️ Season **{season}** restarted: {pairs} merged into a new alliance since the "
                                   "ranking. Without an admin choice the new alliance takes the higher place of its "
                                   "sources (the same as when the card at the start gets no answer). To leave them out "
                                   "instead: `/draft cancel`, then `/draft start` - the bot asks on a card before the "
                                   "start.",
    "draft_log_restart_merges": "🔀 Ranking check before the restart of season **{season}** - merged (the remaining "
                                "alliance keeps the higher place): {merged} · kept in the ranking despite a merge "
                                "(admin decision): {kept} · left out after a merge into a new alliance (admin "
                                "decision): {dropped}.",
    "draft_log_restart_late_season": "⚠️ {id}: the restart of season **{season}** did not finish before the season "
                                     "start (stfc.pro did not answer, or the bot was restarted) - no automatic restart "
                                     "now. The old territory selection stays cancelled. Please decide by hand: "
                                     "`/draft start` with the season start date offers a late start with the frozen "
                                     "ranking.",
    "draft_restart_waiting": "⏳ Season **{season}**: the restart voted by the Senate ({id}) has not finished yet{wait}. "
                             "The old territory selection is cancelled. `/draft cancel` stops the restart.",
    "draft_restart_waiting_stfc": " - it waits for stfc.pro (next try {next}, at the latest until {until})",
    "draft_log_restart_stopped": "🛑 {user} stopped the waiting restart of season **{season}** ({id}). The old "
                                 "territory selection stays cancelled.",
    "draft_log_final_post_failed": "🚨 Season **{season}** is finished, but the final allocations could not be posted. "
                                   "Qoda History and the sheet are updated anyway; the bot posts the result again "
                                   "later.",
    "draft_final_what": "the final allocations of season {season}",
    "rank_late_done": "❌ Season **{season}** already has a finished territory selection. A second one only comes "
                      "from a Senate restart vote; use `/draft correct` for changes.",
    "rank_log_dup_held": "⏸️ The territory selection of season **{season}** is stopped: {tags} is now used by another "
                         "alliance on stfc.pro (card above).",
    "rank_log_dup_resolved": "✅ The tag conflict for season **{season}** is solved - the territory selection starts.",
    "rank_log_dup_start": "⚠️ {user} started the territory selection of season **{season}** despite the tag conflict.",
    "rank_monitor_dup_hint": "Until this is solved, the start stops and asks you. Apply the rename now with the button "
                             "below (only if the Admiral stayed the same).",
    "rank_merge_new_t": "Merge Into a New Alliance - Decide",
    "rank_merge_new_card": "⚠️ Season **{season}**: {sources} seem to have merged into the new alliance **[{target}]**, "
                           "which is not in the ranking. The territory selection does not start before you decide:\n• **[{target}] gets the higher place** - [{target}] takes the highest place "
                           "of {sources}; the other places drop out and the reserve moves up.\n• **Drop both** - "
                           "{sources} leave the ranking and [{target}] gets no place; the reserve moves up.\nWithout "
                           "an answer by {until}, [{target}] gets the higher place. The bot does not set Discord "
                           "roles or contacts for [{target}] yet - please check them by hand.",
    "rank_btn_merge_new_z": "[{target}] gets the higher place", "rank_btn_merge_new_drop": "Drop both",
    "rank_merge_new_what_z": "[{target}] gets the higher place", "rank_merge_new_what_drop": "{sources} leave the ranking",
    "rank_log_merge_new_choice": "🔀 {user} decided for season **{season}**: {what}.",
    "draft_held_gone_t": "Kept Alliance [{tag}] Missing - Decide",
    "draft_held_gone_card": "⚠️ Draft monitor: **[{tag}]** (start rank {rank}) was kept at the start although it was "
                            "missing in the server list of stfc.pro. It is still missing there, and now its own "
                            "alliance page is gone too ({hours} h, {obs} checks). The bot does not dissolve it on its "
                            "own:\n• **Dissolve** - handled like a dissolved alliance (rule 4.1), everyone below "
                            "moves up.\n• **Keep** - it stays in the territory selection; no further card.",
    "draft_held_btn_dissolve": "Dissolve [{tag}]", "draft_held_btn_keep": "Keep [{tag}]",
    "draft_held_back": "ℹ️ [{tag}] is visible on stfc.pro again - nothing was dissolved, the card is closed.",
    "draft_log_held_keep": "🧭 {user}: [{tag}] stays in the territory selection although stfc.pro does not show it.",
    "draft_log_held_dissolve": "🧭 {user}: [{tag}] is dissolved (admin decision) - handled like a detected "
                               "dissolution.",
    "draft_shrink_t": "Alliance [{tag}] Shrank - Merge?",
    "draft_shrink_card": "⚠️ Draft monitor: **[{tag}]** (start rank {rank}) has only **{now}** players now, {pct}% less "
                         "than its start base of {base} (seen twice, at least 30 minutes apart). No merge was detected "
                         "(less than 60% of its start members in one other draft alliance). Nothing was changed. If it merged, choose the alliance it merged into - "
                         "the bot then handles it like a detected merge.",
    "draft_shrink_cands": "Start members now in (10% or more): {cands}.",
    "draft_shrink_no_cands": "No other draft alliance has 10% or more of its start members.",
    "draft_shrink_stale": "ℹ️ [{tag}] was already handled meanwhile (merge, dissolution or drop) - nothing changed.",
    "draft_log_shrink_mass": "⚠️ Draft monitor: {n} of {total} draft alliances look shrunk by more than 30% at the "
                             "same time - this looks like wrong player counts on stfc.pro, so no cards were posted.",
    "draft_shrink_btn_merge": "Merged into [{tag}]", "draft_shrink_btn_keep": "No merge - keep [{tag}]",
    "draft_log_shrink_keep": "🧭 {user}: no merge for [{tag}] - it keeps its place.",
    "draft_log_shrink_merge": "🔀 {user}: [{src}] merged into [{dst}] (admin decision) - handled like a detected merge.",
    "rank_start_missing_t": "Alliance Missing at the Start - Decide",
    "rank_start_missing_card": "⚠️ Season **{season}**: these alliances are missing on stfc.pro at the start, also on "
                               "their own alliance page and 30 minutes later. stfc.pro can be wrong, so the bot does "
                               "not drop them on its own. Please decide for each:\n• **Drop** - the alliance leaves "
                               "the ranking and the reserve moves up.\n• **Keep** - it keeps its place.\nThe territory "
                               "selection starts as soon as all are decided. Without an answer by {until} the "
                               "undecided ones are dropped.",
    "rank_btn_start_drop": "Drop [{tag}]", "rank_btn_start_keep": "Keep [{tag}]",
    "rank_btn_start_dropall": "Drop all open",
    "card_try_again": "⏳ The bot is working on this right now - please try again in a minute.",
    "rank_start_what_drop": "drop it", "rank_start_what_keep": "keep it in the ranking",
    "rank_log_start_missing_choice": "🧭 {user} decided for season **{season}**: [{tag}] - {what}.",
    "rank_log_start_missing_wait": "⏸️ The territory selection of season **{season}** waits for your decision on "
                                   "missing alliances: {tags} (card above, until {until}).",
    "rank_log_start_missing_timeout": "🧭 No answer on the missing alliances of season **{season}** - left out: "
                                      "{tags}.",
    "rank_log_start_page_found": "✅ Season **{season}**: {tags} were missing in the alliance list of stfc.pro, but "
                                 "their own alliance page still shows members - they keep their place.",
    "rank_log_start_page_unreachable": "⏳ Season **{season}**: the alliance page of {tags} on stfc.pro does not "
                                       "answer - the start tries again at {when}.",
    "rank_log_merge_new_wait": "⏸️ The territory selection of season **{season}** waits for the decision on a merge "
                               "into a new alliance (card above, until {until}).",
    "rank_log_merge_new_timeout": "🔀 No answer on the merge of {sources} into [{target}] (season **{season}**) - "
                                  "[{target}] gets the higher place.",
    "rank_log_merge_dropped_start": "🔀 Start of season **{season}**: left out after a merge into a new alliance "
                                    "(admin decision): {tags}.",
    "rank_merge_new_decide_first": "⚠️ {sources} merged into the new alliance {target} before the start. Please decide "
                                   "on the card in the admin channel first, then run `/draft start` again.",
    "rank_monitor_footer": "Nothing is changed now. At the start the bot leaves out alliances that are gone and the "
                           "reserve moves up.",
    "rank_card_hint": "⚠️ {tags} seems to be gone. Unless you change it here, the start uses A [{a}] · B [{b}].",
    "rank_log_start_excluded": "Start of season **{season}**: excluded alliances left out (the reserve moved up): {tags}",
    "rank_log_start_changes": "Start of season **{season}** from the frozen ranking - left out: {dropped} · "
                              "renamed: {renamed} · merged (the remaining alliance keeps the higher place): "
                              "{merged}.",
    "draft_ranking_merged": "\n🔗 Merged since the ranking: {pairs}",
    "draft_ranking_merge_keep_hint": "\n↪️ To keep a merged alliance in the ranking anyway, use its button below, then "
                                     "run `/draft start` again.",
    "draft_ranking_merge_kept": "\n🔀 Kept despite a merge (admin decision): {pairs}",
    "draft_ranking_merge_dropped": "\n🔀 Left out after a merge into a new alliance (admin decision): {tags}",
    "draft_log_fewer": "[{tag}] took fewer territories than allowed: {n} of {count} (confirmed twice by {user}).",
    "draft_log_short": "[{tag}] confirmed a pick after which not every following alliance can get its full number "
                       "({user}).",
    "draft_ranking_title": "📋 Territory selection - Season {season}",
    "draft_ranking_group": "**Ranks {low}-{high} · {count} territories:** {tags}",
    "draft_ranking_qoda": "Alliance A: **[{a}]** · Alliance B: **[{b}]** - they are asked first and pick before "
                          "everyone else (rule 3).",
    "draft_ranking_how_title": "How it works",
    "draft_ranking_how": "The bot pings each alliance in turn (its Territory representative - without one, the "
                         "Admiral). No confirmed pick after **{remind} hours**: a reminder also pings the Admiral and "
                         "Vice Admiral. You have **{hours} hours** - submit the names or your territory.lol link with "
                         "the button. Missing the deadline moves you down one rank (rule 4.4). The current map is "
                         "posted after every pick.",
    "draft_reminder": "⏰ {ping} **Reminder [{tag}]:** it is still your turn - the deadline is {when} ({rel}). Submit "
                      "or confirm your territories with the buttons here: {link}",
    "draft_qoda_reminder": "⏰ {ping} **Reminder {tags}:** please decide on your Qoda claim (keep or pass) - the "
                           "other alliances are waiting: {link}",
    "draft_picked_title": "✅ [{tag}] picked (rank {rank})", "draft_picked_text": "**{names}** - {user}",
    "draft_missed": "⏰ **[{tag}]** did not pick in time and moves down to rank {down} ({down_count} territories). "
                    "**[{up}]** moves up to rank {up_rank} ({up_count} territories) and is next.",
    "draft_missed_last": "⏰ **[{tag}]** did not pick in time - as the last alliance it stays on rank {rank} and gets "
                         "a new deadline.",
    "draft_missed_qoda": "⏰ **[{tag}]** did not pick in time and loses the first pick - it picks on its regular rank.",
    "draft_missed_qoda_swap": "⏰ **[{tag}]** did not pick in time as Qoda A. The roles swap: **[{other}]** now picks "
                              "first as Qoda A, then [{tag}] picks as Qoda B.",
    "draft_missed_qoda_chain": "⏰ **[{tag}]** did not pick in time as Qoda {role}. It keeps the Qoda pick and gets "
                               "{hours} more hours.",
    "draft_missed_qoda_fixed": "⏰ **[{tag}]** did not pick in time as Qoda B again. To keep the Qoda rotation "
                               "working, it gets these territories: **{names}**.",
    "draft_btn_help": "Call for help",
    "draft_check_slow": "⏳ The check is taking longer, please wait …",
    "draft_check_unclear": "The bot could not finish the check yet. When you confirm, it checks again for up to 3 "
                           "minutes - if it is still unclear then, your pick is accepted under reservation and the "
                           "admins check it.",
    "draft_short_rejected": "❌ **{names}** would leave later alliances without their full number of territories "
                            "(rule 4.2 level 1). Pick fewer territories or a different set - or press **Call for "
                            "help** and the admins help you.",
    "draft_needs_help_42": "❌ Your full number of territories is only possible with a rule 4.2 violation. Pick fewer "
                           "territories (you will be asked twice) or press **Call for help** on your turn card - the "
                           "admins help you.",
    "draft_help_outdated": "This button is outdated - the board has changed. Please submit again.",
    "draft_help_sent": "🆘 The admins have been asked for help. The selection is paused while they help you.",
    "draft_help_called": "🆘 **[{tag}]** asked the admins for help - the territory selection is paused while "
                         "they help.",
    "draft_help_resolved": "▶️ The admins have helped **[{tag}]** - the selection continues.",
    "draft_help_resolved_outdated": "▶️ The open help request is outdated - the selection continues.",
    "draft_undone_to": "↩️ The admins took back the picks up to **[{tag}]** ({tags}). **[{tag}]** picks again.",
    "draft_turn_deadend": "⚠️ Your full number of territories is only possible with a rule 4.2 violation. Either pick "
                          "fewer territories (you will be asked twice) or press **Call for help** - the admins help you.",
    "draft_turn_full_ok": "✅ The admins allow your full number of territories for this turn (rule 4.2 hint and "
                          "shortfall accepted). Submit and confirm your pick.",
    "draft_turn_fewer_set": "ℹ️ The admins set your number of territories for this turn to {count}.",
    "draft_turn_repick": "🔁 The admins have helped - please submit your pick again.",
    "draft_resume_check_failed": "⚠️ {user} The bot restarted while it was checking the pick of **[{tag}]** - the pick "
                                 "could not be saved. Please submit it again (at least 1 hour is left).",
    "draft_resume_board_changed": "⚠️ {user} The bot restarted while it was checking the pick of **[{tag}]**, and the "
                                  "board has changed since then - the pick was not saved. Please pick again (at "
                                  "least 1 hour is left).",
    "draft_turn_full_again": "✅ Your full number of territories ({count}) is possible again - pick as usual.",
    "draft_turn_check_undone": "↩️ Your pick was taken back after the admin check - please pick again. Your remaining "
                               "time continues (at least 1 hour).",
    "draft_check_reserved": "⏳ Your pick is saved **under reservation**: it is unclear whether later alliances are "
                            "affected, a manual check is pending. The selection is paused until the admins decide.",
    "draft_check_resumed": "▶️ The check of the last pick is finished - the selection continues.",
    "draft_check_undone": "↩️ The admins took back the pick of **[{tag}]** after the check - **[{tag}]** picks again.",
    "draft_suggest_short_hint": "⚠️ Every possible set leaves later alliances short - this suggestion does too.",
    "draft_help_kind_s": "shortfall",
    "draft_help_kind_d": "full count only with a rule 4.2 violation",
    "draft_help_card_t": "🆘 Help request [{tag}]",
    "draft_help_card_s": "[{tag}] called for help: its pick would leave later alliances without their full number "
                         "(shortfall). Submitted pick: {names}. The selection is paused (reason: help); afterwards the "
                         "remaining time continues (at least 1 hour).",
    "draft_help_card_d": "[{tag}] called for help: its full number ({count}) is only possible with a rule 4.2 "
                         "violation. Submitted pick: {names}. The selection is paused (reason: help); afterwards the "
                         "remaining time continues (at least 1 hour).",
    "draft_help_card_cause": "The pick that caused it: [{cause}] - \"Undo to [{cause}]\" takes back all picks up to "
                             "and including it.",
    "draft_help_card_nocause": "No causing pick can be found. Instead of an undo: restart the draft or fix it with "
                               "/draft amend.",
    "draft_help_btn_full_s": "Full count (shortfall accepted)",
    "draft_help_btn_full_d": "Full count – 4.2 hint and shortfall accepted",
    "draft_help_btn_fewer": "Fewer territories",
    "draft_help_btn_fewer_d": "Fewer territories (5.1.5)",
    "draft_help_btn_undo": "Undo to [{tag}]",
    "draft_help_btn_restart": "Restart draft",
    "draft_help_btn_repick": "Repick - [{tag}] picks again",
    "draft_help_no_fewer": "There is no smaller set without a rule 4.2 violation - use one of the other options.",
    "draft_help_act_full": "full count accepted",
    "draft_help_act_fewer": "fewer territories ({count})",
    "draft_help_act_full_again": "full count possible again ({count}), nothing changed",
    "draft_help_act_undo": "undo to [{tag}]",
    "draft_help_act_restart": "restart",
    "draft_help_act_repick": "repick (the alliance picks again)",
    "draft_log_resume_check": "🔁 [{tag}]: pick check continued after a bot restart - result: {result}. {detail}",
    "draft_log_help_called": "🆘 [{tag}] called for help ({kind}) - {user}. The selection is paused.",
    "draft_log_help_decided": "🆘 Help request [{tag}]: {act} - {user}.",
    "draft_log_help_pick_gone": "⚠️ Help request [{tag}]: the stored pick is no longer possible - please decide again "
                                "(/draft status).",
    "draft_log_help_undo_gone": "⚠️ Undo: the causing pick has changed in the meantime - nothing was taken back.",
    "draft_log_cards_outdated": "{n} help/check card(s) closed as outdated ({why}); their pause reason was removed.",
    "draft_check_card_t": "⏳ Pick under reservation [{tag}]",
    "draft_check_card": "[{tag}] picked {names}. The bot could not decide within 3 minutes whether later alliances "
                        "still get their full number. The pick is saved under reservation, the selection is paused "
                        "(reason: unknown_check).",
    "draft_check_state_checking": "The bot keeps checking in the background for up to 30 minutes and updates this card.",
    "draft_check_state_fine": "Check finished: fine - the selection continues.",
    "draft_check_state_short": "Check finished: **shortfall** - later alliances lose territories. Please decide.",
    "draft_check_state_unclear": "Check finished without a result after 30 minutes. Please decide.",
    "draft_check_btn_fine": "Pick is fine – resume",
    "draft_check_btn_undo": "Undo pick",
    "draft_log_check_reserved": "⏳ [{tag}]: pick accepted under reservation (check unclear after 3 minutes) - the "
                                "selection is paused.",
    "draft_log_check_fine": "✅ Background check for [{tag}] finished: fine. The pause reason was removed.",
    "draft_log_check_short": "⚠️ Background check for [{tag}] finished: shortfall. The selection stays paused.",
    "draft_log_check_unclear": "⚠️ Background check for [{tag}] finished without a result after 30 minutes.",
    "draft_log_check_fine_by": "✅ Pick of [{tag}] marked as fine - {user}.",
    "draft_log_check_undo_by": "↩️ Pick of [{tag}] taken back after the check - {user}.",
    "draft_log_check_still_paused": "The selection stays paused (open reasons: {reasons}).",
    "draft_restart_pending_qoda": "🔄 Restart pending - Qoda is being decided. The new territory selection starts "
                                  "at the latest {until}.",
    "draft_restart_pending_wait": "ℹ️ A restart is already pending (waiting for the Qoda decision) - a second restart "
                                  "request is not possible now.",
    "rank_btn_proposal": "Use proposal now",
    "rank_card_restart_hint": "🔄 Restart: the hand-picked Qoda alliance {tags} is no longer in the draft. The restart "
                              "waits for this card until {until} - without an answer the proposal applies (the "
                              "remaining hand-picked alliance + the next eligible one, A/B by rank).",
    "rank_card_proposal_used": "Closed - the proposal is used (\"Use proposal now\").",
    "rank_log_proposal_now": "👑 Season {season}: proposal used now - {user}. The waiting start begins.",
    "draft_log_restart_waits_qoda": "🔄 Season {season}: restart waits for the \"Change Qoda\" card - hand-picked "
                                    "{tags} is missing. Deadline {until}, then the proposal applies.",
    "draft_log_qoda_card_reminder": "⏰ Season {season}: the restart still waits for the \"Change Qoda\" card "
                                    "(deadline {until}).",
    "draft_missed_moved": "[{tag_down}] moves down to rank {down} ({down_count} territories), **[{up}]** moves up to "
                          "rank {up_rank} ({up_count} territories).",
    "draft_paused": "⏸️ The territory selection is paused ({user}).",
    "draft_resumed": "▶️ The territory selection continues ({user}).",
    "draft_resumed_deadline": "▶️ The territory selection continues ({user}). [{tag}] now has until {when}.",
    "draft_skipped": "⏭️ **[{tag}]** was skipped ({user}).",
    "draft_no_pick": "⏭️ **[{tag}]** (rank {rank}) cannot pick: no free Tier 1 territory is left, and every "
                     "selection needs one. If an admin takes back a selection with /draft undo, it gets its turn "
                     "again; otherwise the admins can assign territories with /draft correct after the end.",
    "draft_log_no_pick": "[{tag}] (rank {rank}) skipped automatically - no free Tier 1 territory left.",
    "draft_reopened": "▶️ The selection was finished and is open again - the alliances skipped for lack of a free Tier 1 "
                      "get their turn again, by rank.",
    "draft_reopened_post": "⚠️ No longer final: an admin took back a selection with /draft undo. The new allocations "
                           "follow when the selection is finished.",
    "draft_undo_corrected": "ℹ️ These allocations were already corrected - please use /draft correct.",
    "draft_nothing_to_undo": "ℹ️ No selection to take back.",
    "draft_undone": "↩️ The selection of **[{tag}]** was taken back - it is their turn again ({user}).",
    "draft_extended": "⏳ **[{tag}]** has more time: until {when} ({user}).",
    "draft_cancelled": "🛑 The territory selection was cancelled ({user}).",
    "draft_final_title": "🏁 Territory allocations - Season {season}", "draft_free": "Free for all",
    "draft_final_corrected": "🏁 Territory allocations - Season {season} (corrected)",
    "draft_corrected_by": "Corrected by {user} after the alliances agreed on these changes:",
    "draft_superseded": "⚠️ Superseded by the corrected allocations: {url}",
    "draft_correct_none": "ℹ️ There is no finished territory selection to correct.",
    "draft_correct_running": "ℹ️ The selection is still running - corrections are only possible after the end.",
    "draft_correct_bad": "⚠️ This is not a territory.lol map link.",
    "draft_correct_errors": "⚠️ The corrected map cannot be used:\n{errors}",
    "draft_correct_same": "ℹ️ The map is the same as the current allocations - nothing to correct.",
    "draft_correct_title": "Correction - Season {season}",
    "draft_correct_hint": "Changes per alliance. Click **Apply correction** to post the corrected allocations.",
    "draft_correct_warnings": "Please check",
    "draft_correct_unknown": "{name} is not part of Season {season}.",
    "draft_correct_missing": "Missing in the map: {tags} - start from the map link in the final post.",
    "draft_correct_double": "{name} is assigned to more than one alliance.",
    "draft_correct_blocked": "{names} cannot be held (tutorial zone).",
    "draft_correct_count": "[{tag}] would have {n} territories - rank {rank} allows at most {count}.",
    "draft_correct_stranded": "Free afterwards and claimable by nobody (rule 4.2): {names}.",
    "draft_log_corrected": "Season {season}: allocations corrected by {user}.\n{changes}",
    "draft_log_title": "Territory Selection",
    "draft_log_started": "Season {season} started by {user}.",
    "draft_log_scheduled": "Season {season} scheduled by {user} for {when}.",
    "draft_log_launched": "Season {season} started as scheduled.",
    "draft_log_unscheduled": "Scheduled selection for season {season} cancelled by {user}.",
    "draft_start_failed_public": "⚠️ The territory selection could not start. The admins are informed - please "
                                 "wait for their message.",
    "draft_log_turn_reposted": "♻️ [{tag}] (rank {rank}): the turn card was missing - posted again, deadline "
                               "unchanged.",
    "draft_log_turn_repost_failed": "⚠️ The turn card for [{tag}] (rank {rank}) could not be posted ({error}), "
                                    "attempt {n}. Please check the territory channel and the bot's rights there. Next "
                                    "try: {when}.",
    "draft_repost_no_channel": "no message - territory channel missing or not allowed",
    "draft_log_post_failed": "⚠️ [{tag}] (rank {rank}): the selection is saved, but the public message could not be "
                             "posted. The selection goes on; the bot posts the message again later.",
    "draft_log_qoda_post_failed": "⚠️ [{tag}]: the Qoda answer is saved, but the public message could not be "
                                  "posted. The bot posts it again later.",
    "draft_log_post_retried": "ℹ️ The public message for {what} was posted late (an earlier attempt had failed).",
    "draft_log_post_gave_up": "⚠️ The public message for {what} could not be posted after {n} attempts ({reason}) - "
                              "the bot gives up; please post the information by hand.",
    "rank_log_merge_new_start": "ℹ️ Season {season}: {sources} merged into the new alliance [{target}] before the "
                                "start. Not applied automatically - the sources are handled like missing alliances "
                                "(use /draft amend after the start if needed).",
    "draft_log_start_failed": "🚨 Season {season}: the territory selection could not start ({reason}). It is stopped "
                              "and will not try again - usually a missing channel permission. Fix it, then "
                              "/draft cancel and /draft start again (before the season start; after it a new "
                              "start by command is not possible yet).",
    "draft_log_failed_cancelled": "Failed selection for season {season} cancelled by {user}.",
    "draft_log_early": "⚠️ Season {season}: {user} confirmed a start before the date of rule 1.3.4 ({day}).",
    "draft_log_cleared": "Channels cleared for the new season: {channels}.",
    "qoda_rules_title": "📜 Qoda rotation - how the bot applies rule 3",
    "qoda_rules_text": "**In rotation (3.1):** of the top 6 (ranking snapshot, 2.2.2), the two alliances that have "
                       "waited longest since their last turn - never had one comes first, a tie goes to the higher "
                       "rank. The higher-ranked of the two is **Alliance A**, the other **Alliance B**.\n"
                       "**Had their turn:** whoever was A or B in the last 3 seasons - no matter if they kept or "
                       "passed Qoda (3.4.3). Missing the Qoda first pick counts as passing.\n"
                       "**Blocked (3.1.1):** whoever held Qoda in the last 30 weeks (= the last 2 seasons) is "
                       "skipped. Passing is not holding.\n"
                       "**Keep or pass (3.4):** both answer here with the buttons.\n"
                       "· Both keep → A picks first, then B, before everyone else (3.5.1): A takes Qoda + Framtid "
                       "**or** Duportas (3.5.2), B takes Nujord + the other one (3.5.3).\n"
                       "· One passes → the other picks first without 3.5/3.6 (3.4.1, 3.4.4); the passing alliance "
                       "picks at its regular rank.\n"
                       "· Both pass → everyone picks by rank (3.4.2). Either of the two may still take Qoda in "
                       "its regular turn - that counts as holding Qoda (3.1.1); another alliance taking it does "
                       "not.\n"
                       "Admins check the proposal before the start and can change it.",
    "qoda_rules_state": "Current rotation",
    "qoda_rules_state_text": "Based on the Season {season} ranking - top 6: {top6}\n"
                             "Last 3:\n{last}\nHad their turn (last 3 seasons): {done}\n"
                             "Blocked (held in the last 2 seasons, 3.1.1): {held}",
    "qoda_rules_last_line": "  Season {season} - top 6: {top6}",
    "qoda_rules_last_bare": "  Season {season}",
    "qoda_history_title": "👑 Qoda history",
    "qoda_history_empty": "No Qoda decisions yet.",
    "qoda_history_line": "**Season {season}** - A: {a} · B: {b}",
    "qoda_history_passed": "{tag} (passed)",
    "qoda_history_lost": "{tag} (passed (lost))",
    "qoda_history_footer": "Kept when the channel is cleared · source: sheet tab Qoda History",
    "draft_log_missed": "[{tag}] missed the deadline → rank {down}; [{up}] moved up.",
    "draft_log_missed_last": "[{tag}] missed the deadline on rank {rank} (last alliance) - new deadline. Admins: "
                             "decide whether to wait or /draft skip.",
    "draft_log_missed_qoda": "[{tag}] missed the Qoda first pick and picks on its regular rank.",
    "draft_log_season_started_running": "⚠️ Season {season} has started, but the territory selection is still "
                                        "running (status: {status}). Nothing happens automatically - please decide "
                                        "how to finish it (/draft status).",
    "draft_log_missed_qoda_swap": "[{tag}] missed its turn as Qoda A - roles swapped, [{other}] is now Qoda A, [{tag}] "
                                  "is Qoda B on rank {down}.",
    "draft_log_missed_qoda_swap_again": "[{tag}] missed its turn as Qoda A again - roles swapped back (swap {n} in "
                                        "this draft): [{other}] is Qoda A, [{tag}] is Qoda B on rank {down}. This can "
                                        "repeat - please check.",
    "draft_log_missed_qoda_chain": "[{tag}] missed its turn as Qoda {role} - now rank {rank} with up to {count} "
                                   "territories, 4 more hours, Territory/Admiral/Vice pinged.",
    "draft_log_missed_qoda_fixed": "[{tag}] missed its Qoda B turn at 3 territories - fixed allocation: {names}.",
    "draft_log_missed_qoda_fixed_failed": "[{tag}] missed its Qoda B turn at 3 territories, but no valid fixed "
                                          "allocation exists - it got 4 more hours instead. Please check.",
    "draft_log_done": "Season {season} is complete - final allocations posted.",
    "draft_log_done_unposted": "Season {season} is complete - the final allocations are not posted yet (the bot tries "
                               "again).",
    # Karten in den Log-Kanälen
    "yes": "yes", "no": "no",
    "log_t_setup": "Settings Changed", "log_f_changes": "⚙️ Changes",
    "vlog_t_add_failed": "Could Not Add to Ticket",
    "rlog_t_report": "New RoE Report", "rlog_t_resolved": "Report Resolved", "rlog_t_unsolved": "Report Closed · unsolved",
    "rlog_t_deleted": "Report Post Deleted", "rlog_t_forum_failed": "Forum Not Created",
    "rlog_f_id": "🆔 Report", "rlog_f_where": "📍 Posted in", "rlog_f_thread": "🧵 Thread", "rlog_f_sides": "🤝 Sides",
    "rlog_f_how": "✅ How", "rlog_f_alliance": "🛡️ Alliance",
    "rlog_f_todo": "🛠️ To do",
    "rlog_forum": "alliance forum", "rlog_unrepresented": "unrepresented forum",
    "rlog_unrep_nobody": "unrepresented forum (alliance has nobody registered - not RoE compliant)",
    "rlog_f_resolution": "📋 Resolution", "rlog_how_agreed": "both sides agreed", "rlog_how_silent": "no answer from [{other}] within {days} days",
    "rlog_why_inactive": "no activity for {days} days", "rlog_why_deleted": "closed {days} days ago - the sheet keeps it",
    "rlog_forum_todo": "create `{name}` by hand in the RoE reports category",
    "rolelog_member_ranked": "main rank replaces Member", "rolelog_member_unranked": "no main rank anymore",
    "rolelog_guest_other": "player of another server", "rolelog_guest_home": "player of server 401",
    "rolelog_t_added": "Role Given", "rolelog_t_removed": "Role Removed", "rolelog_t_leader": "Leadership Role Changed",
    "rolelog_f_role": "🎭 Role", "rolelog_f_by": "✍️ By", "rolelog_f_member": "👤 Member",
    "admiral_t_changed": "Admiral Changed on stfc.pro", "admiral_t_new_alliance": "New Alliance on stfc.pro",
    "admiral_f_stfc": "👑 Admiral on stfc.pro", "admiral_f_sheet": "📄 Admiral in the sheet",
    "admiral_f_discord": "👤 Discord", "admiral_not_linked": "not linked",
    "leader_t_left": "Leader Left the Alliance", "leader_f_position": "👑 In the sheet", "leader_f_now": "➡️ Now in",
    "leader_left": "The bot rights for [{tag}] are paused. Admins: remove the entry from the sheet with the button.",
    # Spiele (Paket 10)
    "games_title": "Games", "games_off_short": "off",
    "games_channel_taken": "⚠️ This channel is already used for {game} - each game needs its own channel.",
    "games_count_set": "✅ Counting continues at **{n}**.",
    "games_not_on": "ℹ️ Counting is not switched on - set its channel first with /setup games.",
    "count_board_title": "🤦 Leaderboard of Shame",
    "count_board_desc": "Count up one number per post - the same person never twice in a row. Maths and a comment "
                        "after the number are fine, links and pictures are not. A wrong number ends the round and "
                        "everything starts again at 1.",
    "count_board_empty": "Nobody has broken the chain yet.",
    "count_board_line": "**{rank}.** <@{user}> - {n}× broken",
    "count_board_stats": "🏆 Record: **{record}**",
    "count_round_over": "💥 Round over at **{reached}** - broken by {user}. Start again at **1**!",
    "count_board_link": " 📌 [Leaderboard of Shame]({url})",
    "count_twice": "{user} wait for someone else - nobody counts twice in a row.",
    "count_start": "{user} a new round has started - begin with **1**.",
    "count_repeat": "{user} **{number}** is already counted - next is **{next}**.",
    "count_reject_media": "{user} no pictures or stickers in counting - post **{next}** as text.",
    "count_reject_link": "{user} no links in counting - post **{next}** without the link.",
    "count_reject_too_long": "{user} that is over 500 characters - post **{next}** with a shorter comment.",
    "count_restored": "🔁 **{number}** - counted for {user}, who deleted it.",
    "count_topic": "🏆 Record: {record}",
    "gif_only": "{user} only GIFs in this channel 🎞️",
    "word_only": "{user} one word per post (max. 30 characters, no links or emojis) ✍️",
    "word_twice": "{user} let someone else add the next word ✍️",
    # Abstimmungen (Paket 9a)
    "setup_vote_notes": "🗳️ Vote notes (discussion channels)",
    "panel_senate_title": "🏛️ Senate Proposals",
    "panel_senate_text": "Senators can propose a vote here. Each proposal is first discussed openly - supporters (👍) "
                         "and opponents (👎) are shown by name. When the discussion phase ends, the bot starts the "
                         "vote if there is enough support - the card shows the deadline and how much is needed.\n\n"
                         "The vote itself is secret and runs exactly 3 days. One vote per Senator, at most 2 "
                         "Senators per alliance. Without 51 % participation a vote fails.",
    "panel_senate_button": "New proposal",
    "panel_admiral_title": "⚓ Admiral Proposals",
    "panel_admiral_text": "Admirals can propose a vote here. Each proposal is first discussed openly - supporters (👍) "
                          "and opponents (👎) are shown by name. When the discussion phase ends, the bot starts the "
                          "vote if there is enough support - the card shows the deadline and how much is needed.\n\n"
                          "The vote itself is secret and runs exactly 3 days. One vote per alliance, cast by its "
                          "Admiral. Without 51 % participation a vote fails.",
    "panel_admiral_button": "New proposal",
    "vote_modal_senate": "Senate proposal", "vote_modal_admiral": "Admiral proposal",
    "vote_modal_edit": "Edit proposal",
    "vote_f_title": "Title", "vote_f_text": "Proposal",
    "vote_f_text_hint": "What should be decided, and why?",
    "vote_f_options": "Options",
    "vote_f_options_desc": "Leave empty for Yes / No - or 2 to 5 options, one per line.",
    "vote_f_options_hint": "Option A\nOption B\nOption C",
    "vote_f_text_hint_ai": "What should be decided, and why? Any language - you check the English version first.",
    "vote_f_ends": "⏰ Ends", "vote_f_participation": "👥 Participation", "vote_f_result": "📊 Result",
    "vote_f_outcome": "🏁 Outcome",
    "vote_options_too_few": "⚠️ Give at least 2 options (one per line) - or leave the field empty for Yes / No.",
    "vote_options_too_many": "⚠️ At most 5 options.",
    "vote_options_twice": "⚠️ Every option may appear only once.",
    "vote_options_too_long": "⚠️ An option may have at most 80 characters.",
    "vote_empty": "⚠️ Title and proposal must not be empty.",
    "vote_not_configured": "ℹ️ Votes are not set up yet - an admin has to set their channels with /setup channels.",
    "vote_no_seat_senate": "🔒 Only Senators of eligible alliances can do this (at most 2 per alliance).",
    "vote_no_seat_admiral": "🔒 Only Admirals of eligible alliances can do this.",
    "vote_no_ballot_senate": "🔒 You have no Senate seat for this vote. Eligible: Senators of the listed alliances, "
                             "at most 2 per alliance.",
    "vote_no_ballot_admiral": "🔒 Only the Admirals of the listed alliances vote here (Vice Admirals do not).",
    "vote_no_ballot_role": "🔒 Only members with the role shown above vote here.",
    "vote_no_ballot_everyone": "🔒 Only people who can see this channel vote here.",
    "vote_similar": "A similar proposal was declined on {date}: **{title}**",
    "vote_posted": "✅ Your proposal is up: {link}\nDiscussion until {until}. Then the bot starts the vote if there are "
                   "at least {n} supporters (👍) and at least {m} more supporters than opponents (👎).",
    "vote_edited": "✅ Saved. Supporters (👍) and opponents (👎) start again from zero.",
    "vote_edit_closed": "🔒 The proposal can only be changed during the discussion.",
    "vote_withdraw_closed": "🔒 The vote has already started - only admins can stop it now.",
    "vote_withdrawn": "✅ Withdrawn.",
    "vote_support_closed": "🔒 The discussion of this proposal is over.",
    "vote_own": "ℹ️ You cannot support or oppose your own proposal.",
    "vote_author_only": "🔒 Only the author can do this.",
    "vote_gone": "⚠️ This proposal no longer exists.",
    "vote_b_second": "I support this", "vote_b_against": "Against",
    "vote_b_edit": "Edit", "vote_b_withdraw": "Withdraw", "vote_b_mine": "My vote",
    "vote_card_author": "✍️ Proposed by", "vote_card_roe": "📜 Changes the RoE",
    "vote_card_for": "👍 Supporters ({n})", "vote_card_against": "👎 Opponents ({n})",
    "vote_card_not_counted": "🚫 Not counted ({n})",
    "vote_card_edited": "✏️ Edited", "vote_card_edited_value": "{n}× - supporters and opponents were reset",
    "vote_card_status": "📌 Status", "vote_card_footer": "{id} · {kind}",
    "vote_status_discussion": "💬 In discussion - ends {until}. The bot then starts the vote if there are at least "
                              "{n} supporters (👍) and at least {m} more supporters than opponents (👎).",
    "vote_status_queued": "⏳ Waiting to start.",
    "vote_status_queued_at": "⏳ Waiting - the vote can start {when}.",
    "vote_status_voting": "🗳️ Voting in {channel} - ends {end}.",
    "vote_status_done": "🏁 Decided - archive: {link}",
    "vote_card_removed": "🧹 This message is removed {when} - everything stays in the archive.",
    "vote_status_withdrawn": "↩️ Withdrawn by the author - archive: {link}",
    "vote_status_expired": "⌛ Not enough support when the discussion ended - archive: {link}",
    "vote_status_cancelled": "🛑 Cancelled - {note} Archive: {link}",
    "vote_note_cancelled": "cancelled by {user}.",
    "vote_support_dropped": "{n} support/opposition click(s) no longer counted at the end of the discussion (seat or alliance eligibility lost): {who}.",
    "vote_support_fallback": "Eligibility check at the end of the discussion was inconclusive after {n} retries - all stored clicks were counted.",
    "votelog_t_support_retry": "Support Recheck Delayed",
    "vote_support_retry": "{id} ({title}): eligibility data looked incomplete ({reason}) - retrying next minute (attempt {attempt}/{max_tries}).",
    "vote_who_senate": "🏛️ Eligible alliances (Senators, max. 2 each)",
    "vote_who_admiral": "⚓ Eligible alliances (one vote each, cast by the Admiral)",
    "vote_who_role": "👥 Eligible (one vote per person with this role)",
    "vote_who_everyone": "🌐 Eligible (one vote per person)",
    "vote_who_everyone_value": "Everyone who can see this channel.",
    "vote_nobody_eligible": "none",
    "vote_participation": "{n} of {of}",
    "vote_participation_final": "{n} of {of} ({pct} %)",
    "vote_secret_hint": "The vote is secret: only the participation is shown. You can change your vote until the end.",
    "vote_open_hint": "The vote is open: the result shows who voted for what, but only after the end. You can change "
                      "your vote until the end.",
    "vote_open_cast": "🔓 This vote is open: your choice will be shown with your name when it ends.",
    "vote_f_open_choice": "🔓 {option}",
    "vote_runoff_suffix": " (run-off)",
    "prop_card_title": "📝 Proposal: {title}", "vote_card_title": "🗳️ Vote: {title}",
    "vote_closed": "🔒 This vote is closed.",
    "vote_key_problem": "⚠️ Votes cannot be stored right now - the admins have been told.",
    "vote_key_missing": "The vote key is missing - no vote can start or be counted. Set it up as described in the "
                        "design (section 4c).",
    "vote_key_mismatch": "The vote key does not match the key this vote was started with - it was held and cannot be "
                         "counted until the old key is back.",
    "vote_mine_none": "ℹ️ No vote stored for you yet.",
    "vote_mine_senate": "🔍 Your vote: **{option}**",
    "vote_mine_admiral": "🔍 The vote of [{tag}]: **{option}** (cast by {by})",
    "vote_cast_senate": "✅ Your vote: **{option}**. You can change it until {end}.",
    "vote_cast_admiral": "✅ Vote of [{tag}]: **{option}**. You can change it until {end}.",
    "vote_reminder": "⏰ {role}The vote **{title}** ends {end} - {n} of {of} have voted.",
    "vote_seat_lost_senate": "{user} [{tag}] lost the Senate seat",
    "vote_seat_lost_role": "{user} [{tag}] no longer has the role",
    "vote_seat_gained_role": "{user} [{tag}] got the role",
    "vote_seat_dropped": " - the vote cast was removed",
    "vote_seat_gained_senate": "{user} [{tag}] got a Senate seat",
    "vote_seat_admiral_lost": "{user} is no longer Admiral of [{tag}] - the vote stays with the alliance",
    "vote_seat_admiral_gained": "{user} is now Admiral of [{tag}]",
    "vote_cancel_none": "ℹ️ No open proposal or running vote with this number.",
    "vote_cancel_done": "✅ {id} cancelled.",
    "vote_ref_invalid": "❌ Use a number like PROP-0001 or VOTE-0001 (from the footer of the card).",
    "vote_repost_none": "❌ {id} has no card that can be posted again (unknown, cancelled, or already removed - see the archive).",
    "vote_repost_admin": "❌ {id} is an admin vote without a proposal card - use its VOTE number instead.",
    "vote_repost_done": "✅ Card of {id} posted again: {link}",
    "votelog_t_reposted": "Vote Card Posted Again",
    "votelog_t_card_missing": "Vote Card Was Missing",
    "vote_card_missing": "The card was deleted in Discord. The bot posted it again; buttons, votes and deadlines are unchanged.",
    "vote_cancelled_message": "🛑 This vote was cancelled by {user}. No result.",
    "votelog_t_key_missing": "Vote Key Problem", "votelog_t_seats": "Seats Changed During a Vote",
    "votelog_t_channel_missing": "Vote Channel Missing",
    "vote_channel_missing": "At least one configured channel for {kind} votes is missing. Running votes will still "
                            "finish, and missing archive posts or card updates will be caught up once the channel is "
                            "back.",
    "votelog_t_archive_failed": "Vote Archive Failed", "votelog_t_cancelled": "Vote Cancelled",
    "votelog_t_tie": "Run-off Tied Again", "votelog_t_admin_tie": "Admin Vote Tied",
    "vote_tie_admin": "The vote ended in a tie - there is no run-off without the 51 % rule. Archive: {link}",
    "votelog_t_admin_started": "Admin Vote Started",
    "votelog_t_failed_start": "Vote Could Not Start", "votelog_t_failed_vote": "Vote Step Failed",
    "votelog_t_failed_proposal": "Proposal Step Failed", "votelog_t_sizes": "Alliance Sizes Unavailable",
    "vote_sizes_unavailable": "stfc.pro cannot be reached - vote eligibility (minimum alliance members in game) uses "
                              "the last known numbers. The bot tries again every 30 minutes.",
    "vote_step_failed_hint": "The bot tries again every minute; this notice repeats at most once an hour. Usually a "
                             "missing channel permission - please check the bot's rights in the channel.",
    "vote_tie_admins": "The run-off ended in a tie again - archived as Finished (tie): {link}",
    "votelog_f_vote": "🗳️ Vote", "votelog_f_changes": "🔁 Changes", "votelog_f_reason": "⚠️ Reason",
    "arch_proposal": "📝 Proposed by {author} on {date}",
    "arch_roe": "📜 Changes the RoE",
    "arch_text": "**Proposal**",
    "arch_options": "**Options:**",
    "arch_edits": "**Earlier versions ({n})**",
    "arch_support_pro": "👍 Supporters:",
    "arch_support_contra": "👎 Opponents:",
    "arch_support_dropped": "🚫 Not counted (seat/eligibility lost):",
    "arch_closed_withdrawn": "↩️ Withdrawn by the author before the vote.",
    "arch_closed_expired": "⌛ Not enough support when the discussion ended - no vote.",
    "arch_closed_cancelled": "🛑 Cancelled before the vote - {note}",
    "arch_vote": "🗳️ Vote {start} - {end} · eligible: {alliances}",
    "arch_runoff": "🔁 Run-off between the tied options.",
    "arch_result": "🏁 **{result}** - participation {n} of {of} ({pct} %)",
    "arch_voters": "👥 Voted (the choice is not stored):",
    "arch_admin": "🛡️ Started by the admin {author} on {date} · {mode} · {quorum}",
    "arch_open_choice": "🔓 **{option}**:",
    "arch_cancelled": "🛑 The vote was cancelled - {note}",
    "arch_seats": "**Seat changes during the vote**",
    # Admin-Abstimmungen
    "panel_admin_title": "🗳️ Admin Votes",
    "panel_admin_text": "Start a vote yourself - for the Senate, the Admirals or everyone with a role.\n"
                        "**Secret**: like the Senate vote - only the participation is shown, nobody sees who voted "
                        "for what.\n**Open**: at the end, the result shows who voted for what.\n"
                        "In both, the votes are only shown when the vote ends.\n"
                        "**Vote queue**: Senate and Admiral proposals waiting for their vote - with the time they start "
                        "and **Start now** to skip the pause.",
    "panel_admin_button": "Start a vote",
    "panel_queue_button": "Vote queue",
    "vote_queue_title": "📋 Vote queue",
    "vote_queue_empty": "No proposal is waiting for its vote.",
    "vote_queue_line": "**{ref}** · {kind}{roe} · {title}\n  ⏳ {when} - {why}",
    "vote_queue_after_running": "after the running vote",
    "vote_queue_why_running": "a vote of this chamber is running (never two at once)",
    "vote_queue_why_roe_running": "an RoE vote of the other chamber is running",
    "vote_queue_why_gap": "pause after the last vote until {when}",
    "vote_queue_why_roe": "30-day RoE lock until {when}",
    "vote_queue_why_ready": "starts within a minute",
    "vote_queue_after_prev": "after {ref} and its vote",
    "vote_queue_why_ahead": "{ref} of this chamber starts first (never two at once)",
    "vote_queue_footer": "Pick a proposal below for Start now. A running vote of the same chamber always comes first.",
    "vote_queue_pick": "Start a waiting proposal now …",
    "vote_queue_gone": "⚠️ This proposal is no longer waiting - open the queue again.",
    "vote_queue_cannot": "It cannot start now.",
    "vote_queue_confirm": "▶️ Start the vote on **{ref}** ({title}) now?{skip}",
    "vote_queue_skip_gap": "\nThis skips the pause after the last vote (until {when}).",
    "vote_queue_roe_modal": "Override the 30-day RoE lock",
    "vote_queue_roe_reason": "Reason (shown in the admin log)",
    "vote_queue_roe_hint": "Why can this RoE vote not wait?",
    "vote_queue_roe_really": "⚠️ **{ref}** changes the RoE and the 30-day RoE lock is still running. Really start it now?",
    "vote_queue_cancelled": "Cancelled - nothing was started.",
    "vote_queue_working": "⏳ Starting the vote …",
    "vote_queue_failed": "⚠️ The vote could not start - see the bot admin channel.",
    "vote_queue_started": "✅ {ref} started.",
    "vote_queue_f_gap": "Pause skipped (was until)",
    "vote_queue_f_roe": "RoE lock (was until)",
    "votelog_t_queue_started": "Vote Started Early",
    "votelog_t_roe_overridden": "RoE Lock Overridden",
    "vote_parallel_note": "Urgent vote - runs next to {refs}.",
    "vote_menu_title": "🗳️ New admin vote",
    "vote_menu_text": "Choose the type, who votes and the channel - then **Continue** for the text, the options, the "
                      "duration and the 51 % rule. The result is shown only when the vote ends.",
    "vote_menu_mode": "Type", "vote_menu_voters": "Who votes", "vote_menu_role": "Role (only for \"Members of a "
                                                                                "role\")",
    "vote_menu_channel": "Channel for the vote", "vote_menu_next": "Continue", "vote_menu_cancel": "Cancel",
    "vote_menu_closed": "✖️ Closed - no vote was started.",
    "vote_mode_secret": "Secret", "vote_mode_open": "Open",
    "vote_mode_secret_desc": "Like the Senate vote: nobody sees who voted for what.",
    "vote_mode_open_desc": "At the end, everyone sees who voted for what.",
    "vote_voters_senate": "Senate", "vote_voters_admiral": "Admirals", "vote_voters_role": "Members of a role",
    "vote_voters_everyone": "Everyone in the channel",
    "vote_voters_senate_desc": "Senators of eligible alliances, at most 2 votes per alliance.",
    "vote_voters_admiral_desc": "One vote per eligible alliance, cast by its Admiral.",
    "vote_voters_role_desc": "One vote per person with the chosen role.",
    "vote_voters_everyone_desc": "One vote per person who can see the vote channel. Reminder pings @here.",
    "vote_menu_need_role": "Choose the role whose members vote.",
    "vote_menu_need_channel": "Choose the channel for the vote.",
    "vote_menu_no_access": "The bot cannot post in {channel} (needs: view, send messages, embed links).",
    "vote_menu_no_key": "The vote key is missing - secret votes cannot start. Open votes work.",
    "vote_menu_nobody": "Nobody can vote with this choice right now.",
    "vote_menu_cache_incomplete": "The member list is not fully loaded yet (e.g. right after a restart) - please wait "
                                  "a moment and try again.",
    "vote_menu_bad_duration": "⚠️ The duration must be between 1 hour and 14 days.",
    "vote_menu_failed": "⚠️ The vote could not start - see the bot admin channel.",
    "vote_modal_admin": "New admin vote",
    "vote_f_duration": "Duration", "vote_f_duration_desc": "A reminder is sent 24 hours before the end (if longer "
                                                           "than 1 day).",
    "vote_f_quorum": "51 % rule",
    "vote_f_quorum_desc": "Ticked: like the Senate - 51 % must vote, run-off on a tie. Unticked: most votes win.",
    "vote_quorum_on": "51 % rule", "vote_quorum_off": "most votes win",
    "vote_hours": "{n} hours", "vote_days": "{n} days",
    "vote_admin_footer": "Admin vote {id} · {mode} · {quorum}",
    "vote_footer": "{vote} · {prop}",
    "vote_admin_started": "✅ The vote is running: {link}\nEnds {end}. Cancel it with /votes cancel {id}.",
    # Regeln (Paket 9b)
    "panel_rules_button": "Rule change",
    "rules_working": "⏳ Working …", "rules_cancelled": "✖️ Cancelled - nothing was changed.",
    "rules_not_imported": "ℹ️ This rule set is not in the bot yet - an admin imports it with /rules import.",
    "rules_channel_gone": "⚠️ The rules channel no longer exists - import the rule set again.",
    "rules_render_failed": "⚠️ The rules cannot be posted: {reason}",
    "rules_post_failed": "⚠️ Posting failed, the old posts stay: {reason}",
    "rules_published": "✅ Version {version} posted in {channel} ({n} post(s)); the old posts were removed.",
    "rules_delete_failed": "⚠️ {n} old post(s) could not be deleted - the bot needs Manage Messages there.",
    "rules_translation_failed": "The translation failed - the previous one stays up and the bot tries again every "
                                "hour. Missing key: {key}",
    "rules_outdated": "The section was changed after the proposal - the rules were not changed automatically.",
    "rules_applied": "Rules updated to version {version}.",
    "rules_import_title": "Import {ruleset}",
    "rules_import_text": "{n} post(s) in {channel} were read. Confirm to store them as the bot's source. The channel "
                        "stays unchanged until /rules publish.",
    "rules_import_again": "There already is a version - the import becomes the newest version.",
    "rules_import_failed": "⚠️ The posts could not be read as rules ({reason}).",
    "rules_import_differs": "⚠️ The bot cannot rebuild these posts exactly - nothing was imported.",
    "rules_imported": "✅ {ruleset} imported as version {version}. Nothing was changed in the channel - "
                      "/rules publish replaces the posts with the bot's own.",
    "rules_publish_confirm": "Post version {version} of {ruleset} as the bot's own posts and **delete the current "
                             "posts** (also those of admins)?",
    "rules_restore_confirm": "Make version {version} of {ruleset} the newest version (now: {current}) and post it?",
    "rules_edit_title": "Edit {section}",
    "rules_f_wording": "Wording (English)", "rules_f_reason": "Reason",
    "rules_reason_hint": "e.g. typo in 1.2",
    "rules_f_sections": "Sections ({n})", "rules_f_versions": "Versions", "rules_f_posts": "Posts",
    "rules_show_title": "📜 {ruleset}",
    "rules_state_version": "version {version}", "rules_state_unpublished": "not posted by the bot yet",
    "rules_no_section": "⚠️ No such section.", "rules_no_version": "⚠️ No such version.",
    "rules_changed_meanwhile": "⚠️ The rules were changed in the meantime - please start again.",
    "rules_invalid": "⚠️ Not possible: {reason}",
    "rules_saved_not_published": "⚠️ Saved as version {version}, but not posted: {reason}",
    "rules_language_set": "✅ {ruleset} in {language}: {channel} ({n} old post(s) are replaced on the next publish).",
    "rules_language_off": "✅ No more translations in {channel}.",
    "rules_arch_edit_title": "admin edit of {section}",
    "rules_arch_edit": "✍️ Edited by {user} without a vote (version {version}). Reason: {reason}",
    "rules_arch_restore_title": "version {version} restored",
    "rules_arch_restore": "↩️ {user} restored version {version} as version {new}.",
    "rules_err_no_label": "the first line must start with the section's label (e.g. \"A - \" or \"**1.5**\").",
    "rules_err_two_sections": "the wording starts a second section - one section per change.",
    "rules_err_too_long": "the section is too long (max. 1800 characters).",
    "rules_err_empty_text": "the wording is empty.",
    "rules_err_unchanged": "the wording is the same as now.",
    "rules_err_label_taken": "this label already exists.",
    "rules_err_label_changed": "a change keeps the section's label - to add a new point use \"Add a new section after it\".",
    "rules_err_code_fence": "no code blocks (```) in the wording.",
    "rules_err_block_too_long": "a section does not fit into one Discord post.",
    "rules_err_unknown_section": "unknown section.",
    "rules_err_cannot_remove": "this section cannot be removed.",
    "rules_err_bad_action": "unknown action.",
    "rules_err_admin_section": "this section is set by the admins and cannot be changed by a vote.",
    "rules_err_not_admin_section": "only sections set by the admins can be removed here - a rule needs a Senate vote to change.",
    "rules_remove_confirm": "🗑️ Remove **{section}** from **{ruleset}** (version {version}) without a vote? This takes out: {names}\nReason: {reason}\nThe rule posts are posted again afterwards.",
    "rules_arch_remove_title": "admin removal of {section}",
    "rules_arch_remove": "🗑️ Removed by {user} without a vote (version {version}). Reason: {reason}",
    "ruleslog_t_remove": "Rules Section Removed",
    "ruleslog_t_import": "Rules Imported", "ruleslog_t_publish": "Rules Posted", "ruleslog_t_edit": "Rules Edited",
    "ruleslog_t_restore": "Rules Restored", "ruleslog_t_translation": "Rules Translation Failed",
    "ruleslog_f_ruleset": "📜 Rule set", "ruleslog_f_version": "🔢 Version", "ruleslog_f_lang": "🌐 Language",
    "ruleslog_f_diff": "🔁 Change",
    "ruleslog_t_values": "Rule Values · {ruleset} v{version}",
    "rules_value_bands": "territories per rank", "rules_value_min_tier": "minimum tier (no isolated territory)",
    "rules_value_hours": "hours per turn", "rules_value_vote_days": "days a vote must begin before the season",
    "rules_value_qoda_top": "Qoda rotation among the top",
    "rules_value_changed": "**Rule {rule}** changed: {what} {old} → **{new}**.",
    "rules_value_unreadable": "**Rule {rule}** changed, but the bot could not read {what} - it keeps **{old}**. "
                              "Check whether the bot needs an update.",
    "rules_check_update": "**Rule {keys}** changed - check whether the bot needs an update.",
    "rules_changed_info": "Changed without reading a value: rule {keys} (info only).",
    "rules_applies_season": "Applies to the season starting {day}.",
    "rules_applies_next": "The vote began {start}, later than {days} days before the season start {day} (rule 1.2) - "
                          "**applies from the next season**. Admins can apply it now (rule 1.4).",
    "rules_applies_unknown": "No season start is known yet - the bot checks it when the ranking is taken.",
    "rules_values_read": "Rule values the bot reads from the territory rules (current text):",
    "rules_values_season": "Valid for the season starting {day} (rule 1.2):",
    "rules_values_same": "- same as the current text",
    "rules_kept_valid": "Info: version {version} stays valid for the season starting {day} - its vote was in time "
                        "for the season start known back then.",
    "rules_btn_apply_now": "Apply now (rule 1.4)",
    "rules_apply_now_gone": "This change is no longer waiting for the next season.",
    "rules_apply_now_locked": "Not possible any more: the territory draft of this season has already started.",
    "rules_apply_now_done": "Applied now (rule 1.4) by {user}.",
    "rules_apply_now_log": "{user} applied version {version} now (rule 1.4): it applies to the season starting {day}.",
    "rc_modal_title": "Rule change: {ruleset}",
    "rc_f_describe": "What should change?",
    "rc_f_describe_hint": "In your own words, any language - the AI suggests the exact English wording.",
    "rc_f_wording_hint": "Complete text of the section, starting with its label.",
    "rc_wording_title": "Wording of the rule change",
    "rc_pick_ruleset": "Which rules do you want to change?",
    "rc_pick_section": "Section", "rc_pick_action": "Action",
    "rc_action_change": "Change this section", "rc_action_add": "Add a new section after it",
    "rc_action_remove": "Remove this section",
    "rc_b_propose": "Propose", "rc_b_wording": "Edit wording", "rc_b_ai": "Ask AI again", "rc_b_cancel": "Cancel",
    "rc_preview_title": "📜 Rule change: {ruleset} (only you see this)",
    "rc_preview_description": "**Your description:** {text}",
    "rc_need_section": "Choose the section and the action below.",
    "rc_need_wording": "Write the wording for {section} with ✏️ **Edit wording**.",
    "rc_f_reason": "💬 Reason (AI)",
    "rc_ai_missing_key": "ℹ️ No AI is set up - choose the section and write the wording yourself.",
    "rc_ai_quota": "ℹ️ The AI is not available right now (limit reached) - choose the section and write the "
                   "wording yourself.",
    "rc_ai_bad_answer": "ℹ️ The AI suggestion did not fit the rules - choose the section and write the wording "
                        "yourself, or ask again.",
    "rc_ai_unavailable": "ℹ️ The AI is not available right now - choose the section and write the wording yourself.",
    "rc_none_senate": "ℹ️ No rule set can be changed by a Senate vote yet.",
    "rc_none_admiral": "ℹ️ No rule set can be changed by an Admiral vote.",
    # ---------- New proposal: Thema + KI-Prüfung ----------
    "prop_pick_topic": "What is your proposal about?\n"
                       "📜 **RoE** - the Rules of Engagement (at most one RoE change every 30 days)\n"
                       "🚩 **Territory** - the territory rules\n💬 **Other** - anything else",
    "prop_pick_topic_ai": "What is your proposal about?\n"
                          "📜 **RoE** - the Rules of Engagement (at most one RoE change every 30 days)\n"
                          "🚩 **Territory** - the territory rules\n💬 **Other** - anything else\n\n"
                          "You can write in any language. The AI suggests an English version and checks it against "
                          "the rules - you see it first and decide what is posted.",
    "prop_preview_title": "📝 {title} (preview - only you see this)",
    "prop_f_topic": "📂 Topic", "prop_f_rule": "📜 Rules", "prop_f_original": "✍️ Your original",
    "prop_b_propose": "Propose", "prop_b_save": "Save changes", "prop_b_edit": "Edit", "prop_b_ai": "Ask AI again",
    "prop_b_original": "Use my original", "prop_b_cancel": "Cancel", "prop_b_rule": "Make it a rule change",
    "prop_rule_switch": "The AI thinks this would change the rule text ({rules}). To vote on the exact new wording, "
                        "use 📜 **Make it a rule change**.",
    "prop_rule_other_kind": "The AI thinks this would change the rule text ({rules}). Your chamber does not vote on "
                            "changes to these rules - you can still propose it as a normal vote.",
    "prop_rule_edit": "The AI thinks this would change the rule text ({rules}).",
    "prop_card_rule": "The AI thinks this would change the rule text ({rules}).",
    "prop_rule_note": "A normal proposal does not change the rule text itself.",
    "prop_preview_footer_ai": "✨ English wording suggested by AI - check it before you propose.",
    "prop_preview_footer_author": "✍️ Your own wording - the AI only adds notes.",
    "prop_ai_missing_key": "No AI is set up - your text is used as written.",
    "prop_ai_quota": "The AI is not available right now (limit reached) - your text is used as written.",
    "prop_ai_unavailable": "The AI is not available right now - your text is used as written.",
    "prop_ai_bad_answer": "The AI version did not fit - your text is used as written. Try ✨ **Ask AI again** or ✏️ **Edit**.",
    "prop_cancelled": "Cancelled - nothing was posted.",
    "prop_switched": "📜 Switched to a rule change - the new preview follows below.",
    "prop_wording_ai": "✨ English wording suggested by AI, confirmed by the author",
    "arch_original": "**Original by the author:** {title}",
    "rc_rules_changed": "⚠️ The rules were changed in the meantime - please start again.",
    "vote_card_wording": "📜 Wording",
    "vote_wording_ai": "✨ wording suggested by AI, confirmed by the author",
    "vote_wording_author": "✍️ wording by the author",
    "vote_card_ai_notes": "💡 AI notes (advice only)",
    "votelog_t_rules_failed": "Rule Change Not Applied",
    "vote_rules_failed_hint": "The vote passed, but the bot did not change the rules. Please apply it by hand "
                              "(/rules edit). Archive: {link}",
    # vorübergehende Verknüpfungskarte (cogs/linking.py)
    "link_title": "🔗 Member linking",
    "link_desc": "Verified members without a stfc.pro link: **{left}** · this is **{pos} of {left}**.\n"
                 "Pick a suggestion or enter the name by hand - the bot links only after you confirm. "
                 "◀ ▶ browse the list.",
    "link_done": "✅ All verified members are linked.",
    "link_pool": "-# Suggestions from {alliances} alliances ({players} players) on stfc.pro, loaded {when}.",
    "link_pool_loading": "-# Loading the member lists from stfc.pro … suggestions follow in about a minute (🔄).",
    "link_f_member": "👤 Member", "link_f_profile": "🏷️ Server profile name", "link_f_joined": "📅 Joined",
    "link_f_roles": "🎭 Roles", "link_f_hints": "💡 Possible stfc.pro players (a guess - please check)",
    "link_f_player": "🎮 stfc.pro player",
    "link_no_hints": "No similar name found - use **Enter manually** (stfc.pro link, or name + alliance tag) or "
                     "skip.",
    "link_pick": "Pick the matching stfc.pro player",
    "link_btn_prev": "Back", "link_btn_next": "Next", "link_btn_manual": "Enter manually", "link_btn_refresh": "Refresh",
    "link_btn_confirm": "Link", "link_btn_cancel": "Cancel",
    "link_confirm_title": "Link this member?",
    "link_confirm": "{member} ↔ {player}\nNew nickname: `{nick}`\nAdmiral/Vice Admiral roles follow the sheet.",
    "link_working": "⏳ Linking …",
    "link_cancelled": "Cancelled - nothing was changed.",
    "link_linked": "✅ {member} is now linked with {player}.",
    "link_gone": "⚠️ This member is no longer on the server.",
    "link_already": "ℹ️ {member} was linked in the meantime - nothing changed.",
    "link_player_taken": "⚠️ {player} is already linked with {member} - nothing changed.",
    "link_stale": "ℹ️ The suggestions were reloaded - please pick again.",
    "link_manual_title": "Link by hand",
    "link_manual_link": "stfc.pro link or ID (or name + tag below)",
    "link_manual_name": "Player name (copy it from stfc.pro)",
    "link_manual_name_hint": "Exactly as on stfc.pro",
    "link_manual_tag": "Alliance tag",
    "link_manual_tag_hint": "e.g. ABC",
    "link_manual_bad": "⚠️ Please paste a stfc.pro player link, or enter the player name and a valid alliance tag "
                       "(letters and digits, max. 6).",
    "link_guest_note": "ℹ️ Player of server {server}: the member becomes a guest (Guest instead of Member).",
    "link_unavailable": "⚠️ stfc.pro cannot be reached right now - please try again later.",
    "link_no_alliance": "⚠️ There is no alliance [{tag}] on server 401 on stfc.pro.",
    "link_not_found": "⚠️ **{name}** is not in [{tag}] on stfc.pro (no similar name either).",
    "link_not_found_hints": "**{name}** is not in [{tag}] on stfc.pro. Did you mean one of these?",
    "link_log_title": "Member Linked by Admin",
    "link_titlen": "🔗 Member linking · no verification role",
    "link_descn": "Members with neither **Verified** nor **Unverified**: **{left}** · this is **{pos} of {left}**.\n"
                  "**Enter manually** links them with stfc.pro (stfc.pro link, or name + alliance tag; gives "
                  "Verified + Member, Guest for other servers) or **Send to verification** (gives Unverified). "
                  "◀ ▶ browse the list.",
    "link_donen": "✅ Everybody has Verified or Unverified.",
    "link_btn_unverify": "Send to verification",
    "link_verify_note": "ℹ️ Not verified yet: linking also gives **Verified** + **{role}** (like an approved ticket).",
    "link_verify_log": "verified via the linking card",
    "link_unverify_note": "sent to verification from the linking card",
    "link_unverify_done": "✅ {member} has Unverified now and can verify with the Verify button.",
    "link_log_unverify": "Sent to Verification by Admin",
    "link_role_failed": "⚠️ Discord refused the role change - please check the bot's role position.",
    # Allianzumstellung / Führungswechsel / RoE pending (Paketserie c)
    "rename_alliance_t": "Alliance Renamed",
    "rename_alliance_log": "**[{old}]** was renamed to **[{new}]** ({name}) on stfc.pro (same leadership{roe_note}).\nUpdated: {members} nickname(s){sheet_note}{forum_note}.",
    "rename_name_only_log": "The name of **[{tag}]** changed on stfc.pro to **{name}** (tag unchanged; RoE confirmation remains valid).\nSheet update queued.",
    "rename_conflict_t": "Alliance Rename Blocked (Tag Conflict)",
    "rename_conflict_log": "**[{old}]** changed its tag on stfc.pro to **[{new}]** ({name}), but **[{new}]** is already occupied in the sheet{kind_note}.\nAutomatic rename was skipped — please resolve the conflict in the `Alliances` sheet.",
    "rename_forum_failed": " · ⚠️ RoE forum rename failed ({reason})",
    "leader_auto_t": "Alliance Admiral Updated",
    "leader_auto_log": "The Admiral of **[{tag}]** changed stably (≥ 48 h) on stfc.pro from **{old}** to **{new}** ({discord}).\nAdmiral role moved; the old Admiral keeps the rank from stfc.pro and all other roles. RoE confirmation remains valid.",
    "leader_unlinked_t": "New Admiral Not Linked",
    "rename_seen_t": "Alliance change seen (report only)",
    "rename_seen_log": "stfc.pro now shows **[{old}]** ({old_name}) as **[{new}]** ({name}). Automatic renaming is switched off for now - nothing was changed. The bot keeps using **[{old}]** everywhere (sheet, RoE forum, roles, nicknames, ranking and draft) until automatic renaming is switched on, then it renames everything at once. Please do not rename by hand (a partial rename would break the link between sheet, forum and draft) - use **Apply rename now** below to rename everything at once now, as long as the Admiral stayed the same.",
    "btn_apply_rename": "Apply rename now",
    "btn_apply_rename_to": "Apply rename [{old}] → [{new}]",
    "rename_now_done": "✅ Renamed [{old}] → [{new}] everywhere (sheet, RoE forum, roles, nicknames, ranking).",
    "rename_now_same": "ℹ️ Nothing to do - the bot already uses [{new}].",
    "rename_now_leader": "⚠️ Not applied: the Admiral of [{old}] changed (now or within the last 30 days). This rename needs the full process with a new RoE confirmation - it comes with automatic renaming.",
    "rename_now_down": "⚠️ stfc.pro does not answer right now - please try again later.",
    "rename_now_gone": "⚠️ This alliance is no longer listed on stfc.pro - nothing was changed.",
    "rename_now_failed": "⚠️ The rename [{old}] → [{new}] could not be applied - see the admin log (for example, the tag is still in use).",
    "rename_now_log": "✏️ {user} applied the rename [{old}] → [{new}] by hand (Apply rename now).",
    "rename_now_leader_unknown": "\nℹ️ The Admiral could not be compared (not known to the bot or not shown on "
                                 "stfc.pro) - please check that the leadership stayed the same.",
    "leader_seen_t": "Admiral change seen (report only)",
    "leader_seen_log": "The Admiral of **[{tag}]** on stfc.pro changed stably (≥ 48 h) to **{name}**. Automatic handover is switched off for now - nothing was changed. Please update the sheet and roles by hand if needed.",
    "leader_unlinked_log": "The Admiral of **[{tag}]** changed stably (≥ 48 h) on stfc.pro to **{name}**, who is not linked on Discord yet.\nPlease ask **{name}** to link their Discord account — the Admiral role will be granted automatically once linked.",
    "leader_linked_resolved_t": "Pending Admiral Linked",
    "leader_linked_resolved_log": "**{name}** ({discord}) linked their account and was automatically assigned as Admiral of **[{tag}]**.",
    "roe_pending_t": "RoE Re-Confirmation Required",
    "roe_pending_log": "**[{tag}]** {why}{detail}. Please re-confirm the Rules of Engagement.\nUntil confirmed, **[{tag}]** remains eligible in Territory Draft and Senate under proviso (`(RoE pending)`). Without a confirmation the admins decide after 7 days whether the eligibility is revoked.",
    "roe_pending_why_rename_unlike": "was renamed to a clearly different name and the admins requested a new RoE confirmation",
    "roe_pending_why_loophole": "changed its name or tag within 21 days of a leadership change",
    "roe_pending_why_leader": "changed its leadership within 21 days of a name or tag change",
    "roe_pending_remind_t": "RoE Re-Confirmation Reminder #{n}",
    "roe_pending_remind": "**[{tag}]** still needs to re-confirm the Rules of Engagement (pending since {since}, reminder {n}).",
    "roe_rename_card_t": "Alliance renamed - RoE needed?",
    "roe_rename_card": "**[{old}]** is now **[{new}]** (same leadership). The names are not similar:\n**{old_name}** → **{name}**\nThe RoE confirmation stays valid until you decide. Request a new RoE confirmation?",
    "roe_rename_card_remind": "⏰ Still open: is a new RoE confirmation needed for **[{new}]** (formerly [{old}])? Card: {link}",
    "roe_revoke_card_t": "RoE still pending - revoke eligibility?",
    "roe_revoke_card": "**[{tag}]** has not re-confirmed the Rules of Engagement (pending since {since}).\n**Revoke eligibility**: the alliance loses its provisional RoE status (no Senate seats; running votes keep their seats until they end) and is excluded from the draft like a dissolved alliance (skipped if the draft has not started yet).\n**Extend**: ask again in 7 days.",
    "roe_btn_request": "Request RoE",
    "roe_btn_none": "No RoE needed",
    "roe_btn_revoke": "Revoke eligibility",
    "roe_btn_extend": "Extend",
    "roe_card_resolved": "ℹ️ **[{tag}]** is no longer RoE pending - nothing to decide.",
    "roe_log_request": "{user} requested a new RoE confirmation from **[{tag}]** - it is `(RoE pending)` now.",
    "roe_log_none": "{user} decided that **[{tag}]** needs no new RoE confirmation.",
    "roe_log_extend": "{user} extended the RoE deadline of **[{tag}]** - the card comes back in {days} days.",
    "roe_revoked_t": "RoE eligibility revoked",
    "roe_revoked_log": "{user} revoked the eligibility of **[{tag}]** (no RoE confirmation). {where}",
    "roe_revoked_where_draft": "It was excluded from the running draft of season {season} like a dissolved alliance.",
    "roe_revoked_where_start": "It will be skipped at the start of season {season} (the reserve moves up).",
    "roe_revoked_where_none": "No draft is planned or running - only the provisional status was removed. Please check by hand whether anything else is needed.",
    "leader_roles_check_t": "Welcome, Admiral",
    "leader_roles_check": "You are now the Admiral of **[{tag}]** in the bot. Please check your roles on {site}.",
    "leader_unlinked_no_channel": "(The staff reach-out channel is not set - this note replaces the ping to the Commodores.)",
    "leader_unlinked_admin": "The new Admiral **{name}** of **[{tag}]** is still not linked on Discord after {n} pings to the Commodores. From now on the Commodores are pinged weekly.",
    "roe_pending_escalated_t": "RoE Re-Confirmation Escalated to Admins",
    "roe_pending_escalated": "**[{tag}]** has not re-confirmed the Rules of Engagement after 3 reminders (72 h). Admins have been notified; the alliance remains `(RoE pending)` until confirmed or handled by admins.",
    "roe_pending_admin_none": "ℹ️ **[{tag}]** does not currently have an open `(RoE pending)` status.",
    "roe_pending_admin_confirmed_t": "RoE Pending Confirmed by Admin",
    "roe_pending_admin_confirmed_log": "{user} marked **[{tag}]** as RoE-confirmed and cleared `(RoE pending)`.",
    "roe_pending_admin_confirmed_reply": "✅ **[{tag}]** is now RoE-confirmed (`(RoE pending)` cleared).",
    "roe_pending_admin_revoked_t": "RoE Pending Proviso Ended by Admin",
    "roe_pending_admin_revoked_log": "{user} ended the `(RoE pending)` exception for **[{tag}]**. The alliance is now unconfirmed (no provisional Senate/Draft rights).",
    "roe_pending_admin_revoked_reply": "✅ `(RoE pending)` ended for **[{tag}]** — alliance is now unconfirmed.",
}


def t(key: str, **kw) -> str:
    text = T[key]
    return text.format(**kw) if kw else text


# ----------------- Sprache der Person (Formulare, Hinweise) -----------------
from bot401.texts_i18n import TR  # noqa: E402 - Übersetzungen der Nutzer-Texte

LANGS = ("en", "de", "fr", "es", "it", "ru")          # die Sprachen des 401-Servers
FLAGS = {"en": "🇬🇧", "de": "🇩🇪", "fr": "🇫🇷", "es": "🇪🇸", "it": "🇮🇹", "ru": "🇷🇺"}


def lang_of(locale) -> str:
    """Discord-Client-Sprache (interaction.locale, z. B. "de", "es-ES", "en-US") -> Sprachkürzel; sonst Englisch."""
    code = str(getattr(locale, "value", locale) or "").lower()[:2]
    return code if code in LANGS else "en"


def tl(lang: str, key: str, **kw) -> str:
    """Wie t(), aber in der Sprache der Person - fehlt eine Übersetzung, Englisch."""
    text = (TR.get(lang) or {}).get(key) or T[key]
    return text.format(**kw) if kw else text


def tu(interaction, key: str, **kw) -> str:
    """tl() in der Discord-Sprache der Person, die geklickt hat (nur für Antworten, die sie allein sieht)."""
    return tl(lang_of(getattr(interaction, "locale", None)), key, **kw)


def multi(key: str, **kw) -> str:
    """Alle Sprachen untereinander (öffentliche Panels, die jeder gleich sieht): Englisch zuerst, dann mit Flagge."""
    parts = [t(key, **kw)] + [f"{FLAGS[lang]} {tl(lang, key, **kw)}" for lang in LANGS[1:] if key in TR.get(lang, {})]
    return "\n\n".join(parts)
