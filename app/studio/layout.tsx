import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { isStudioEnabled } from "@/authoring/server";

export const dynamic = "force-dynamic";

export const metadata: Metadata = { robots: { index: false, follow: false } };

export default function StudioLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  if (!isStudioEnabled()) notFound();
  return children;
}
