import { expect, test } from "@playwright/test";
import { appendFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { call, ffmpeg, FRESH, plays, project, send, signIn } from "./helpers";

test("asks for the access key and keeps the browser signed in", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Access key").fill("wrong-key");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/key/i).filter({ hasText: /not|wrong/i }).first()).toBeVisible();
  await signIn(page);
  expect(page.url()).not.toContain("key=");
  await page.reload();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
});

test("explains the setup when Claude Code is missing", async ({ page }) => {
  await signIn(page, FRESH);
  await expect(page.getByRole("alert").filter({ hasText: "Tasks cannot run until this is solved" }).first()).toBeVisible();
  await page.goto(`${FRESH}/settings`);
  await expect(page.getByLabel("Problem").first()).toBeVisible();
});

test("project, production, both videos, revision and earlier versions", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "New project" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Ocean currents");
  await dialog.getByRole("checkbox", { name: /Short-form/ }).click();
  await dialog.getByLabel("Long-form resolution").selectOption("1280x720");
  await dialog.getByLabel("Short-form resolution").selectOption("720x1280");
  await dialog.getByLabel("Long-form frame rate").selectOption("25");
  await dialog.getByLabel("Short-form frame rate").selectOption("25");
  await dialog.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("heading", { name: "Ocean currents" })).toBeVisible();
  const id = Number(new URL(page.url()).searchParams.get("id"));

  await send(page, id, `Make both videos. ${ffmpeg("long_form/final_video/a_v001.mp4", "1280x720")} ${ffmpeg("shorts/final_video/a_v001.mp4", "720x1280")}`);
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
  await expect(page.getByRole("log")).toContainText("All done.");
  await expect(page.getByText("long_form/final_video/a_v001.mp4").first()).toBeVisible();

  await page.goto(`/project?id=${id}`);
  expect(await plays(page, /^Long-form, Version 1/)).toEqual({ moved: true, size: "1280x720" });
  expect(await plays(page, /^Short-form, Version 1/)).toEqual({ moved: true, size: "720x1280" });

  await page.goto(`/project?id=${id}&tab=instructions`);
  await page.getByLabel("Kind of work").selectOption("video_revision");
  await page.getByLabel(/^For/).selectOption("long");
  await page.getByLabel("What should Claude do?").fill(`Again. ${ffmpeg("long_form/final_video/a_v002.mp4", "1280x720", "red")}`);
  await page.getByRole("button", { name: "Send to Claude" }).click();
  await expect(page.getByRole("heading", { name: /Full video revision 1/ })).toBeVisible();
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();

  await page.goto(`/project?id=${id}&tab=videos`);
  await expect(page.getByLabel("Long-form, Version 2")).toBeVisible();
  await expect(page.getByLabel("Short-form, Version 1")).toBeVisible();
  await page.getByRole("button", { name: /^Version 1/ }).first().click();
  expect(await plays(page, /^Long-form, Version 1/)).toMatchObject({ moved: true });
  await page.goto(`/project?id=${id}&tab=tasks`);
  await expect(page.getByText("Revision 1: Full video revision")).toBeVisible();
});

test("a new production is planned first, and its steps start on request", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Planned", ["long"]);
  await page.goto(`/project?id=${p.id}&tab=instructions`);
  await page.getByLabel("What should Claude do?").fill("Script [[write scripts/a.md|one]] --- Render on the graphics card [[write work/b.md|two]] --- Finish [[write work/c.md|three]]");
  await expect(page.getByText("Claude first writes a plan in steps")).toBeVisible();
  await page.getByRole("button", { name: "Send to Claude" }).click();
  await expect(page.getByRole("status").getByText("Plan ready")).toBeVisible();
  await expect(page.getByRole("listitem", { name: "Step 2" })).toContainText("Heavy on the GPU");
  await expect(page.getByText("Blender renders 100 frames.")).toHaveCount(0);
  await page.getByRole("button", { name: "2. Render on the graphics card" }).click();
  await expect(page.getByRole("listitem", { name: "Step 2" })).toContainText("Heavy on the GPU: Blender renders 100 frames.");
  await page.screenshot({ path: "test-results/plan.png", fullPage: true });
  await page.getByRole("button", { name: "Start step 1" }).click();
  await expect(page.getByRole("heading", { name: /^Task \d+: Production, step 1/ })).toBeVisible();
  await expect(page.getByText("1 of 3 steps done")).toBeVisible();
  await page.goto(`/project?id=${p.id}`);
  await page.getByRole("button", { name: "Run up to step 3" }).click();
  await expect(page.getByText("3 of 3 steps done")).toBeVisible({ timeout: 20_000 });
  await page.goto(`/project?id=${p.id}`);
  await expect(page.getByRole("heading", { name: "Recent files" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Plan", exact: true })).toHaveCount(0);
});

test("a plan can be closed and opened again", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Closed plan", ["long"]);
  await call(page, "POST", `/projects/${p.id}/tasks`, { type: "production", target_format: "long", instruction: "One [[write scripts/a.md|one]] --- Two [[write work/b.md|two]]" });
  await page.goto(`/project?id=${p.id}`);
  await page.getByRole("button", { name: "Start step 1" }).click();
  await expect(page.getByText("1 of 2 steps done")).toBeVisible();
  await page.goto(`/project?id=${p.id}`);
  await page.getByRole("button", { name: "Close plan" }).click();
  await expect(page.getByRole("heading", { name: "Plan", exact: true })).toHaveCount(0);
  await page.goBack();
  await expect(page.getByText("This plan is closed.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start step 2" })).toHaveCount(0);
  await page.getByRole("button", { name: "Open again" }).click();
  await expect(page.getByRole("button", { name: "Start step 2" })).toBeVisible();
});

test("a project gets a thumbnail", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Pictured", ["long"]);
  await page.goto(`/project?id=${p.id}`);
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");
  await page.getByLabel("Thumbnail picture").setInputFiles({ name: "cover.png", mimeType: "image/png", buffer: png });
  await expect(page.getByAltText("Project thumbnail")).toBeVisible();
  await page.screenshot({ path: "test-results/thumbnail.png", fullPage: true });
  await page.goto("/projects");
  await expect(page.getByRole("link", { name: /Pictured/ }).locator("img")).toHaveAttribute("src", /\/api\/assets\/\d+\/preview/);
  await page.goto(`/project?id=${p.id}`);
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page.getByAltText("Project thumbnail")).toHaveCount(0);
  await page.getByRole("button", { name: /^cover.png/ }).click();
  await page.getByRole("button", { name: "Use as thumbnail" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByAltText("Project thumbnail")).toBeVisible();
});

test("a card is as wide as its thumbnail", async ({ page }) => {
  await signIn(page);
  for (const [name, width, height] of [["Wide picture with quite a long project name", 640, 360], ["Tall picture", 360, 640]] as const) {
    const p = await project(page, name);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="100%" height="100%" fill="teal"/></svg>`;
    const added = await page.request.put(`/api/projects/${p.id}/files?folder=assets/thumbnails&name=a.svg`, { data: svg, headers: { Origin: new URL(page.url()).origin } });
    await call(page, "PATCH", `/projects/${p.id}`, { thumbnail_asset_id: (await added.json()).asset_id });
  }
  await project(page, "No picture");
  await page.goto("/projects");
  const card = (name: RegExp) => page.getByRole("link", { name });
  const width = async (name: RegExp) => (await card(name).boundingBox())!.width;
  await expect.poll(async () => Math.round((await card(/Wide picture/).locator("img").boundingBox())!.width)).toBe(284);
  expect(await width(/Wide picture/)).toBeCloseTo(286.4, 0);
  expect(await width(/Tall picture/)).toBe(208);
  expect(await width(/No picture/)).toBeGreaterThan(320);
  await page.screenshot({ path: "test-results/cards.png" });
});

test("the global library holds characters that rules can name", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Global library" }).click();
  await page.getByRole("button", { name: /^characters/ }).click();
  await page.getByRole("button", { name: "New folder" }).click();
  await page.getByRole("dialog").getByLabel("Name").fill("budi");
  await page.getByRole("dialog").getByRole("button", { name: "Create folder" }).click();
  await expect(page.getByTitle("global_library/characters/budi/")).toBeVisible();
  await expect(page.getByText("This folder is empty.")).toBeVisible();
  await page.getByLabel("Files to add").setInputFiles({ name: "about.md", mimeType: "text/markdown", buffer: Buffer.from("Budi wears a red cap.") });
  await page.getByRole("button", { name: /^about.md/ }).click();
  await expect(page.getByRole("dialog")).toContainText("Budi wears a red cap.");
  await expect(page.getByTitle("global_library/characters/budi/about.md")).toBeVisible();
  await page.screenshot({ path: "test-results/library.png" });
  await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Remove" }).click();
  await expect(page.getByText("This folder is empty.")).toBeVisible();
});

test("entries of the global library are dragged into folders", async ({ page }) => {
  await signIn(page);
  await call(page, "POST", "/library/folders", { path: "drag/inner" });
  await page.goto("/library");
  await page.getByRole("button", { name: /^drag/ }).click();
  await expect(page.getByTitle("global_library/drag/")).toBeVisible();
  await page.getByLabel("Files to add").setInputFiles({ name: "note.md", mimeType: "text/markdown", buffer: Buffer.from("Hello") });
  const file = page.getByRole("button", { name: /^note.md/ });
  await file.dragTo(page.getByRole("button", { name: /^inner/ }));
  await expect(page.getByText("Moved to drag/inner")).toBeVisible();
  await expect(file).toHaveCount(0);
  await page.getByRole("button", { name: /^inner/ }).click();
  await expect(page.getByTitle("global_library/drag/inner/")).toBeVisible();
  await file.dragTo(page.getByRole("navigation", { name: "Folder" }).getByRole("button", { name: "drag" }));
  await expect(page.getByText("This folder is empty.")).toBeVisible();

  // A file from the computer, dropped on the page.
  const data = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(["Dropped"], "dropped.md", { type: "text/markdown" }));
    return transfer;
  });
  const area = page.getByText("This folder is empty.");
  await area.dispatchEvent("dragover", { dataTransfer: data });
  await area.dispatchEvent("drop", { dataTransfer: data });
  await expect(page.getByRole("button", { name: /^dropped.md/ })).toBeVisible();
});

test("heavy work is announced on every page", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Heavy");
  await page.route("**/api/heavy", (route) => route.fulfill({ json: { total_cores: 16, items: [{ task_id: 1, project_name: "Heavy", kind: "cpu", program: "ffmpeg", since: new Date(Date.now() - 65_000).toISOString(), cores: 7.6 }] } }));
  for (const url of ["/", `/project?id=${p.id}`]) {
    await page.goto(url);
    await expect(page.getByRole("status", { name: "Heavy work" })).toContainText(/The processor is working hard.*ffmpeg uses about 8 of 16 cores\. Since .+ \(1:\d\d\)/);
  }
  await page.screenshot({ path: "test-results/heavy.png" });
});

test("a running task shows live progress and can be cancelled and continued", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Cancel me");
  await send(page, p.id, "Wait. [[write scripts/draft.md|# Draft]] [[once sleep 60]]");
  await expect(page.getByRole("log")).toContainText("draft.md");
  await page.getByRole("button", { name: "Cancel task" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel task" }).click();
  await expect(page.getByRole("status").getByText("Cancelled")).toBeVisible();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
  await expect(page.getByLabel("Attempt")).toHaveValue("2");
});

test("a failure is explained and can be retried", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Broken");
  await send(page, p.id, "Fail. [[once exit 3]]");
  await expect(page.getByRole("status").getByText("Failed")).toBeVisible();
  await expect(page.getByRole("alert").first()).toBeVisible();
  await page.getByRole("button", { name: /Retry|Start over|Continue/ }).first().click();
  await expect(page.getByRole("log")).not.toContainText("fake crash");
});

test("a deletion waits for permission", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Permission");
  await send(page, p.id, "[[write work/old.txt|x]] [[bash rm work/old.txt]]");
  const request = page.getByRole("alert").filter({ hasText: "Permission" });
  await expect(request).toContainText("rm work/old.txt");
  await request.getByRole("button", { name: "Do not allow" }).click();
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
  await page.goto(`/project?id=${p.id}&tab=assets`);
  await page.getByRole("button", { name: /^work/ }).click();
  await expect(page.getByRole("button", { name: /old.txt/ })).toBeVisible();
});

test("a rule conflict asks the user, and the answer continues the work", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Conflict");
  const result = { outcome: "needs_input", summary: "Stopped.", rule_conflicts: [{ rule_file: "GLOBAL_RULES.md", rule: "No red", conflict: "Red was requested", proposed_change: "Allow red" }] };
  await send(page, p.id, `Use red. [[result ${JSON.stringify(result)}]]`);
  const decision = page.getByRole("region", { name: "Your decision" });
  await expect(decision).toContainText("Red was requested");
  const url = page.url();
  await decision.getByLabel("Your answer").fill("Use blue instead.");
  await decision.getByRole("button", { name: "Send answer" }).click();
  const decided = page.getByRole("region", { name: "Your decisions" });
  await expect(decided).toContainText("Use blue instead.");
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
  await expect(page).toHaveURL(url);
  await decided.getByRole("button", { name: /Claude asked/ }).click();
  await expect(decided).toContainText("Red was requested");
  await page.screenshot({ path: "test-results/answers.png", fullPage: true });
});

test("a proposed rule change is saved and the work goes on with one click", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "One click");
  await call(page, "PUT", `/projects/${p.id}/rules`, { name: "SCENE_INSTRUCTIONS.md", content: "# Scenes\n- Nana: sits on the roof." });
  const conflict = { rule_file: "SCENE_INSTRUCTIONS.md", rule: "Nana sits", conflict: "She should stand", proposed_change: "Let her stand", edits: [{ find: "- Nana: sits on the roof.", replace: "- Nana: stands on the roof." }] };
  await send(page, p.id, `Stand. [[result ${JSON.stringify({ outcome: "needs_confirmation", summary: "Stopped.", rule_conflicts: [conflict] })}]]`);
  const decision = page.getByRole("region", { name: "Your decision" });
  await expect(decision).toContainText("- Nana: stands on the roof.");
  const change = decision.getByRole("checkbox", { name: /Save this change/ });
  await change.click();
  await expect(decision.getByRole("button", { name: "Approve and continue" })).toHaveCount(0);
  await change.click();
  await page.screenshot({ path: "test-results/approve-rules.png", fullPage: true });
  await decision.getByRole("button", { name: "Approve and continue" }).click();
  await expect(page.getByText("I approve these rule changes.")).toBeVisible();
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
  const { project: files } = await call<{ project: { name: string; content: string }[] }>(page, "GET", `/projects/${p.id}/rules`);
  expect(files.find((f) => f.name === "SCENE_INSTRUCTIONS.md")!.content).toContain("Nana: stands");
});

test("descriptions are hidden until their title is clicked", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Wordy", ["long"]);
  await call(page, "PATCH", `/projects/${p.id}`, { description: `${"A long description of this video. ".repeat(40)}The very end.` });
  await page.goto(`/project?id=${p.id}&tab=instructions`);
  const text = page.getByText("The very end.");
  const toggle = page.getByRole("button", { name: "Description" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(text).toHaveCount(0);
  await toggle.click();
  await expect(text).toBeVisible();
  await toggle.click();
  await expect(text).toHaveCount(0);
  const tools = page.getByRole("group", { name: "Tools for this task" });
  await expect(tools).toContainText(/Ready:.*FFmpeg/);
  await expect(tools).toContainText("AI Voice Studio did not answer");
  await page.getByLabel("What should Claude do?").fill("Script [[write scripts/a.md|x]] --- Short");
  await page.getByLabel("Kind of work").selectOption("production");
  await page.getByRole("button", { name: "Send to Claude" }).click();
  await expect(page.getByText("Something to look at.")).toHaveCount(0);
  await page.getByRole("button", { name: "1. Script" }).click();
  await expect(page.getByText("Something to look at.")).toHaveCount(1);
  await expect(page.getByText("This is the approach.")).toHaveCount(0);
  await page.goto(`/project?id=${p.id}`);
  await page.getByRole("button", { name: "1. Script" }).click();
  await page.screenshot({ path: "test-results/folded-project.png" });
});

test("rules keep versions and notice changes made elsewhere", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Rules");
  await page.goto(`/project?id=${p.id}&tab=rules`);
  const editor = page.getByLabel("Text of PROJECT_RULES.md");
  await editor.fill("# Project rules\n- The guide wears a yellow jacket.");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Saved as a new version")).toBeVisible();
  await expect(page.getByLabel("Version").first()).toHaveValue("2");
  await page.getByLabel("Version").first().selectOption("1");
  await expect(editor).not.toHaveValue(/yellow jacket/);
  await page.getByRole("button", { name: "Back to the current version" }).click();
  await editor.fill("my unsaved text");
  const rules = await call<{ project: { name: string; path: string }[] }>(page, "GET", `/projects/${p.id}/rules`);
  appendFileSync(path.join(p.folder.path, path.basename(rules.project.find((r) => r.name === "PROJECT_RULES.md")!.path)), "\n- Added on disk.");
  await expect(page.getByText("This file is now at version 3.")).toBeVisible();
  await expect(editor).toHaveValue("my unsaved text");
});

test("files on disk appear by themselves, uploads work, previews open", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Files");
  await page.goto(`/project?id=${p.id}&tab=assets`);
  await expect(page.getByRole("button", { name: /^references/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add files" })).toBeDisabled();
  writeFileSync(path.join(p.folder.path, "notes.json"), '{"a": 1}');
  await page.getByRole("button", { name: /notes.json/ }).click();
  await expect(page.getByRole("dialog")).toContainText('"a": 1');
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /^references/ }).click();
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");
  await page.getByLabel("Files to add").setInputFiles({ name: "guide.png", mimeType: "image/png", buffer: png });
  await page.getByRole("button", { name: /^guide.png/ }).click();
  await expect(page.getByRole("dialog").getByAltText("guide.png")).toBeVisible();
  await page.goto("/assets");
  await page.getByLabel("Search file names").fill("guide");
  await expect(page.getByRole("button", { name: /^guide.png/ })).toBeVisible();
});

test("the chat answers, and hands an idea to the instruction form", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Chatty", ["long"]);
  await page.goto(`/project?id=${p.id}&tab=chat`);
  await page.getByLabel("Message").fill("An idea? [[say Open with **a soda bottle**.]] [[sleep 2]]");
  await page.getByLabel("Message").press("Enter");
  await expect(page.locator("strong", { hasText: "a soda bottle" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Stop answering" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
  await page.getByLabel("Message").fill("[[say Here it is:\n\n```instruction\nMake a video that opens with soda.\n```]]");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("button", { name: "Use as instruction" })).toBeVisible();
  await page.screenshot({ path: "test-results/chat.png" });
  await page.getByRole("button", { name: "Use as instruction" }).click();
  await expect(page.getByLabel("What should Claude do?")).toHaveValue("Make a video that opens with soda.");
  await expect(page.getByText("None yet.")).toBeVisible(); // nothing was sent
  await page.getByRole("link", { name: "Chat", exact: true }).click();
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByRole("heading", { name: "Talk about “Chatty”" })).toBeVisible();
  for (const width of [1360, 700, 390]) {
    await page.setViewportSize({ width, height: 800 });
    const nav = page.getByRole("navigation", { name: "Project" });
    expect(await nav.evaluate((e) => [getComputedStyle(e).overflowX, getComputedStyle(e).overflowY, e.scrollWidth <= e.clientWidth])).toEqual(["visible", "visible", true]);
  }
});

test("rules from the chat are saved with a button", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Ruled", ["long"]);
  await page.goto(`/project?id=${p.id}&tab=chat`);
  await page.getByLabel("Message").fill("[[say Two rules:\n\n```rule:CHARACTERS.md\n- Budi wears a red cap.\n```\n\n```rule-replace:VISUAL_STYLE.md\n# Visual style\n\n- Blocky toys.\n```]]");
  await page.getByRole("button", { name: "Send" }).click();
  const added = page.getByRole("group", { name: "Rule for Characters" });
  await added.getByRole("button", { name: "Add to Characters" }).click();
  await expect(added.getByText("In the project rules")).toBeVisible();
  const replaced = page.getByRole("group", { name: "Rule for Visual style" });
  await replaced.getByRole("button", { name: "Replace Visual style" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Replace" }).click();
  await expect(replaced.getByText("In the project rules")).toBeVisible();
  await page.screenshot({ path: "test-results/rules-chat.png" });
  await page.reload();
  await expect(added.getByText("In the project rules")).toBeVisible();
  const { project: files } = await call<{ project: { name: string; content: string }[] }>(page, "GET", `/projects/${p.id}/rules`);
  expect(files.find((f) => f.name === "CHARACTERS.md")!.content).toBe("# Characters\n\n- Budi wears a red cap.\n");
  expect(files.find((f) => f.name === "VISUAL_STYLE.md")!.content).toBe("# Visual style\n\n- Blocky toys.\n");
});

test("the global chat turns ideas into projects and changes global rules", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Global chat" }).click();
  await expect(page.getByRole("heading", { name: "What should the next video be?" })).toBeVisible();
  await page.getByLabel("Message").fill("[[say An idea and two rules:\n\n```project\nWhy ice floats\nFor children, with a glass of water.\n```\n\n```rule:AUDIO_GUIDELINES.md\n- No kazoo.\n```\n\n```rule-replace:CHARACTER_CONSISTENCY.md\n# Character consistency\n\n- Hats stay on.\n```]]");
  await page.getByRole("button", { name: "Send" }).click();
  const added = page.getByRole("group", { name: "Rule for Audio guidelines" });
  await added.getByRole("button", { name: "Add to Audio guidelines" }).click();
  await expect(added.getByText("In the global rules")).toBeVisible();
  const replaced = page.getByRole("group", { name: "Rule for Character consistency" });
  await replaced.getByRole("button", { name: "Replace Character consistency" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Replace" }).click();
  await expect(replaced.getByText("In the global rules")).toBeVisible();
  await expect(page.getByText("This chat: 10 tokens read, 5 written, $0.010 at API prices")).toBeVisible();
  await page.screenshot({ path: "test-results/global-chat.png", fullPage: true });
  const { rules } = await call<{ rules: { name: string; content: string }[] }>(page, "GET", "/rules/global");
  expect(rules.find((r) => r.name === "AUDIO_GUIDELINES.md")!.content).toMatch(/Narration comes first[^]+\n\n- No kazoo\.\n$/);
  expect(rules.find((r) => r.name === "CHARACTER_CONSISTENCY.md")!.content).toBe("# Character consistency\n\n- Hats stay on.\n");
  await page.getByRole("button", { name: "Use as new project" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Name")).toHaveValue("Why ice floats");
  await expect(dialog.getByLabel("Description")).toHaveValue("For children, with a glass of water.");
  await expect(dialog.getByRole("checkbox", { name: /Long-form/ })).toBeChecked();
  await dialog.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("heading", { name: "Why ice floats" })).toBeVisible();
  await page.goto("/chat");
  await page.getByRole("button", { name: "Delete chat" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.getByRole("heading", { name: "What should the next video be?" })).toBeVisible();
});

test("cleaning up deletes the chosen group only", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Clean me");
  await send(page, p.id, `Draft. ${ffmpeg("long_form/renders/d_v001.mp4", "640x360")} [[write work/tmp/x.txt|temporary]] [[bash head -c 2000000 /dev/zero > $TMPDIR/big.bin]]`);
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
  await page.goto("/storage");
  const row = page.getByRole("listitem").filter({ has: page.getByRole("link", { name: "Clean me" }) });
  await expect(row.getByRole("button", { name: "Move to drive" })).toBeDisabled();
  await expect(row).toContainText(/and .+ temporary files of tasks/);
  await row.getByRole("button", { name: /Clean up/ }).click();
  await row.getByRole("checkbox", { name: "Draft videos" }).click();
  await page.screenshot({ path: "test-results/storage.png" });
  await row.getByRole("button", { name: /^Delete/ }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete for good" }).click();
  await expect(page.getByText("Files deleted")).toBeVisible();
  await row.getByRole("button", { name: /Clean up/ }).click();
  await expect(row.getByRole("checkbox", { name: "Packages and caches" })).toBeVisible();
  await expect(row.getByRole("checkbox", { name: "Draft videos" })).toHaveCount(0);
});

test("Fish Audio works with the connection of the Claude account or with a checked API key", async ({ page }) => {
  await signIn(page);
  await page.goto("/integrations");
  await expect(page.getByText("No API key is saved.")).toBeVisible();
  const field = page.getByPlaceholder("Paste the key here");
  await expect(field).toHaveAttribute("type", "password");
  await expect(page.getByRole("button", { name: "Check and save key" })).toBeDisabled();
  await field.fill("sk-fish-not-a-real-key-0123456789");
  await page.getByRole("button", { name: "Check and save key" }).click();
  await expect(page.getByText("Fish Audio did not answer.")).toBeVisible();
  await expect(field).toHaveValue("sk-fish-not-a-real-key-0123456789");
  await expect(page.getByRole("button", { name: "Delete key" })).toHaveCount(0);
  await page.getByLabel("Model").selectOption("s3-pro-free");
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Model")).toHaveValue("s3-pro-free");
  await field.fill("");
  await page.getByRole("button", { name: "Use the connection" }).click();
  await expect(page.getByText("Speech spends credits", { exact: false })).toBeVisible();
  await page.getByRole("alertdialog").getByRole("button", { name: "Use the connection" }).click();
  await expect(page.getByText("Claude uses the Fish Audio connection of your Claude account.")).toBeVisible();
  await expect(page.getByLabel("Model")).toHaveValue("s3-pro-free");
  await page.screenshot({ path: "test-results/fish-audio.png", fullPage: true });
  await page.getByRole("button", { name: "Turn off" }).click();
  await expect(page.getByText("No API key is saved.")).toBeVisible();
});

test("settings ask before giving tasks more freedom", async ({ page }) => {
  await signIn(page, FRESH);
  await page.goto(`${FRESH}/settings`);
  await page.getByRole("switch", { name: /Ask before deleting/ }).click();
  await page.getByRole("button", { name: "Save settings" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await page.reload();
  await expect(page.getByRole("switch", { name: /Ask before deleting/ })).toBeChecked();
  await page.getByRole("switch", { name: /Ask before deleting/ }).click();
  await page.getByRole("button", { name: "Save settings" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Yes, change it" }).click();
  await page.waitForTimeout(500);
  await page.reload();
  await expect(page.getByRole("switch", { name: /Ask before deleting/ })).not.toBeChecked();
});

test("the project menu stays in view, and another page starts at its top", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Long chat");
  await page.goto(`/project?id=${p.id}&tab=chat`);
  await page.getByLabel("Message").fill(`[[say ${"A long answer.\n\n".repeat(80)}The end.]]`);
  await page.getByLabel("Message").press("Enter");
  await expect(page.locator("p", { hasText: /^The end\.$/ })).toBeInViewport();
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
  const nav = page.getByRole("navigation", { name: "Project" });
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(500);
  expect((await nav.boundingBox())!.y).toBe(0);
  await page.screenshot({ path: "test-results/menu.png" });
  await page.setViewportSize({ width: 700, height: 800 });
  await expect.poll(async () => (await nav.boundingBox())!.y).toBe(56); // below the header of small screens
  await page.setViewportSize({ width: 1360, height: 900 });
  await nav.getByRole("link", { name: "Rules" }).click();
  await expect(page.getByRole("heading", { name: "Project rules and scene instructions" })).toBeInViewport();
  await nav.getByRole("link", { name: "Chat" }).click();
  await expect(page.locator("p", { hasText: /^The end\.$/ })).toBeInViewport();
});

test("the load of the computer is shown on the queue", async ({ page }) => {
  await signIn(page);
  await page.goto("/queue");
  const graph = page.getByRole("img", { name: /^CPU in the last 5 minutes: now \d+%/ });
  await expect(graph).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole("img", { name: /^RAM in the last 5 minutes: now .+GB/ })).toBeVisible();
  const { samples } = await call<{ samples: { gpu: number | null }[] }>(page, "GET", "/load");
  await expect(page.getByRole("img", { name: /^GPU in the last 5 minutes: now \d+%/ })).toHaveCount(samples.at(-1)!.gpu === null ? 0 : 1);
  await page.waitForTimeout(6000);
  await graph.hover();
  await expect(graph).toContainText(/\d+% \d\d:\d\d:\d\d/);
  await page.screenshot({ path: "test-results/load.png" });
});

test("automatic approval asks first, then allows without questions", async ({ page }) => {
  await signIn(page, FRESH);
  await page.goto(`${FRESH}/queue`);
  const toggle = page.getByRole("switch", { name: /Approve automatically/ });
  await toggle.click();
  await page.screenshot({ path: "test-results/auto.png" });
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await expect(toggle).not.toBeChecked();
  await toggle.click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Yes, approve automatically" }).click();
  await expect(toggle).toBeChecked();
  await page.reload();
  await expect(toggle).toBeChecked();
  await toggle.click();
  await expect(toggle).not.toBeChecked();
});

test("every page opens without errors, on a computer and on a phone", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  await signIn(page);
  for (const width of [1360, 390]) {
    await page.setViewportSize({ width, height: 850 });
    for (const [url, title] of [["/", "Dashboard"], ["/projects", "Projects"], ["/chat", "Global chat"], ["/queue", "Production queue"], ["/assets", "Asset library"], ["/library", "Global library"], ["/rules", "Global rules"], ["/activity", "Activity logs"], ["/storage", "Storage"], ["/integrations", "Integrations"], ["/settings", "Settings"]]) {
      await page.goto(url);
      await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
      await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${url} at ${width}`).toBeTruthy();
    }
  }
  expect(problems).toEqual([]);
});
