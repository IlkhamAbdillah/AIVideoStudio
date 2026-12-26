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
  await decision.getByLabel("Your answer").fill("Use blue instead.");
  await decision.getByRole("button", { name: "Send answer" }).click();
  await expect(page.getByText("Use blue instead.")).toBeVisible();
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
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

test("cleaning up deletes the chosen group only", async ({ page }) => {
  await signIn(page);
  const p = await project(page, "Clean me");
  await send(page, p.id, `Draft. ${ffmpeg("long_form/renders/d_v001.mp4", "640x360")} [[write work/tmp/x.txt|temporary]]`);
  await expect(page.getByRole("status").getByText("Completed")).toBeVisible();
  await page.goto("/storage");
  const row = page.getByRole("listitem").filter({ has: page.getByRole("link", { name: "Clean me" }) });
  await expect(row.getByRole("button", { name: "Move to drive" })).toBeDisabled();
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

test("every page opens without errors, on a computer and on a phone", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  await signIn(page);
  for (const width of [1360, 390]) {
    await page.setViewportSize({ width, height: 850 });
    for (const [url, title] of [["/", "Dashboard"], ["/projects", "Projects"], ["/queue", "Production queue"], ["/assets", "Asset library"], ["/rules", "Global rules"], ["/activity", "Activity logs"], ["/storage", "Storage"], ["/integrations", "Integrations"], ["/settings", "Settings"]]) {
      await page.goto(url);
      await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
      await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${url} at ${width}`).toBeTruthy();
    }
  }
  expect(problems).toEqual([]);
});
