import HelpPageClient from "./HelpPageClient";

export const metadata = {
  title: "Help Center",
  description:
    "Learn how to set up a module, choose a grading mode, release feedback and view student results in AI Education Pilot.",
  alternates: { canonical: "/help" },
};

export default function Page() {
  return <HelpPageClient />;
}
