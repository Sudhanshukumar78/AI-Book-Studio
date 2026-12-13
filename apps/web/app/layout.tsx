import type { Metadata } from "next";
import "./styles.css";

export const metadata: Metadata = {
  title: "Universal AI Writing & Publishing Studio",
  description: "A professional workspace for planning, writing, designing, and publishing books.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
