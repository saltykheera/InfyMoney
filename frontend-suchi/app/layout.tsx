import { Geist, Geist_Mono } from "next/font/google"

import "./globals.css"
import { DottedWaveBackground } from "@/components/dotted-wave-background"
import { ThemeProvider } from "@/components/theme-provider"
import { TooltipProvider } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

const fontSans = Geist({ subsets: ["latin"], variable: "--font-sans" })

const fontMono = Geist_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
})

export const metadata = {
  title: "Suchi — Voice Newspaper Companion",
  description:
    "Talk with your daily newspaper in English, Hinglish, Hindi, and Indian languages powered by Sarvam AI and Pipecat.",
}

export const viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={cn(
        "light antialiased",
        fontMono.variable,
        "font-sans",
        fontSans.variable
      )}
    >
      <body className="bg-neutral-100/80 text-neutral-900">
        <ThemeProvider>
          <TooltipProvider>
            <DottedWaveBackground />
            <div className="relative z-10 flex h-dvh flex-col overflow-hidden">
              {children}
            </div>
          </TooltipProvider>
        </ThemeProvider>
      </body>
    </html>
  )
}
