import { expect, type Page } from "@playwright/test";
import { KEY } from "../playwright.config";

export const FRESH = "http://127.0.0.1:18781";
export const ffmpeg = (out: string, size: string, color = "teal", seconds = 2) =>
  `[[bash ffmpeg -v error -f lavfi -i testsrc2=size=${size}:rate=25:duration=${seconds} -f lavfi -i sine=duration=${seconds} -vf drawbox=color=${color}:t=20 -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest -movflags +faststart ${out}]]`;

export async function signIn(page: Page, base = "") {
  await page.goto(`${base}/open?key=${KEY}`);
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  // The tests run side by side and should not wait for each other in the queue.
  if (!base) await call(page, "PUT", "/settings", { values: { max_concurrent_tasks: 8 } });
}

export async function call<T>(page: Page, method: string, path: string, data?: unknown): Promise<T> {
  const response = await page.request.fetch(`/api${path}`, { method, data, headers: { Origin: new URL(page.url()).origin } });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

export async function project(page: Page, name: string, kinds = ["long", "short"]) {
  const formats = kinds.map((kind) => ({ kind, fps: 25, ...(kind === "long" ? { width: 640, height: 360 } : { width: 360, height: 640 }) }));
  return call<{ id: number; folder: { path: string } }>(page, "POST", "/projects", { name, formats });
}

export async function send(page: Page, id: number, instruction: string) {
  await page.goto(`/project?id=${id}&tab=instructions`);
  await page.getByLabel("Kind of work").selectOption("general"); // a new production would only be planned
  await page.getByLabel("What should Claude do?").fill(instruction);
  await page.getByRole("button", { name: "Send to Claude" }).click();
  await expect(page.getByRole("heading", { name: /^Task \d+/ })).toBeVisible();
}

/** Plays the video and returns whether time passed and a picture was decoded. */
export const plays = (page: Page, label: RegExp) =>
  page.getByLabel(label).first().evaluate(async (element) => {
    const video = element as HTMLVideoElement;
    video.muted = true;
    await video.play();
    await new Promise((done) => setTimeout(done, 500));
    video.pause();
    return { moved: video.currentTime > 0.1, size: `${video.videoWidth}x${video.videoHeight}` };
  });
