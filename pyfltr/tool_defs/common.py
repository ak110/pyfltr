from pyfltr.tool_types import StructuredOutputSpec

JS_COMMON_TARGETS: list[str] = [
    "*.js",
    "*.jsx",
    "*.mjs",
    "*.cjs",
    "*.ts",
    "*.tsx",
    "*.mts",
    "*.cts",
]

DOTNET_COMMON_TARGETS = ("*.cs", "*.csproj", "*.sln", "*.slnx", "Directory.Build.props")

CARGO_SHORT_OUTPUT = StructuredOutputSpec(
    inject=["--message-format=short", "--color=never"],
    conflicts=["--message-format", "--color"],
    before_argument="--",
)
