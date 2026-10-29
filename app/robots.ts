import type { MetadataRoute } from "next";
export default function robots(): MetadataRoute.Robots {
  const base = process.env.NEXT_PUBLIC_SITE_URL ?? "http://localhost:3000";
  return {
    rules: [
      { userAgent: "*", allow: "/", disallow: ["/studio", "/api/"] },
      // Training-data crawlers only; search and citation agents (OAI-SearchBot, ChatGPT-User,
      // PerplexityBot...) stay allowed by the rule above.
      {
        userAgent: [
          "GPTBot",
          "CCBot",
          "Google-Extended",
          "anthropic-ai",
          "Bytespider",
          "Applebot-Extended",
        ],
        disallow: "/",
      },
    ],
    sitemap: `${base}/sitemap.xml`,
  };
}
