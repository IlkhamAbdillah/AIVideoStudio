"use client";

import { Chats } from "@/components/chat";
import { PageHeader } from "@/components/common";

export default function GlobalChat() {
  return (
    <>
      <PageHeader title="Global chat" note="For ideas for new projects, and for the rules that apply to all of them. To talk about one video, use the chat of its project." />
      <Chats project={null} />
    </>
  );
}
