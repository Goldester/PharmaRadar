import { readFileSync, writeFileSync } from "node:fs"
const names = ["react", "react-dom", "scheduler", "lucide-react", "tailwindcss", "vite"]
const text = names
  .map((name) => {
    const dir = "node_modules/" + name + "/"
    const { version } = JSON.parse(readFileSync(dir + "package.json", "utf8"))
    return name + " " + version + "\n\n" + readFileSync(dir + (name === "vite" ? "LICENSE.md" : "LICENSE"), "utf8")
  })
  .join("\n\n")
writeFileSync("dist/THIRD_PARTY_NOTICES.txt", text.replaceAll("\r\n", "\n"))
