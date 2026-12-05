import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  weight: ["300", "400", "500", "600", "700", "800"],
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

const APP_TITLE = "CryptoChat PQ-SC — Post-Quantum Cryptography Demo";
const APP_DESCRIPTION =
  "An educational chat demo exploring ML-KEM (FIPS 203) key encapsulation with Serpent-256-CBC, plus interactive cipher and lattice visualizers. Server-mediated prototype, not end-to-end encrypted.";

export const metadata = {
  title: APP_TITLE,
  description: APP_DESCRIPTION,
  keywords: [
    "post-quantum",
    "ML-KEM",
    "Kyber",
    "Serpent",
    "cryptography",
    "educational demo",
  ],
  openGraph: {
    title: APP_TITLE,
    description: APP_DESCRIPTION,
    type: "website",
  },
};

export default function RootLayout({ children }) {
  return (
    <html
      lang="en"
      className={`${inter.variable} ${jetbrainsMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">{children}</body>
    </html>
  );
}
