import Link from "next/link";

export default function NotFound() {
  return <p>This page does not exist. <Link href="/" className="underline">Go to the dashboard</Link></p>;
}
