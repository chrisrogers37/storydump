import { ExampleSelection } from "@/components/landing/example-selection"
import { Header } from "@/components/layout/header"
import { Footer } from "@/components/layout/footer"

export default function MarketingLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <div className="flex min-h-svh flex-col">
      <ExampleSelection>
        <Header />
        <main id="main" className="flex-1">{children}</main>
      </ExampleSelection>
      <Footer />
    </div>
  )
}
