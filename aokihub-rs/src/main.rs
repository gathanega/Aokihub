mod bot;
mod gt;
mod items;
mod lua_host;
mod scripts;
mod storage;
mod ui;

use std::path::PathBuf;

enum Mode {
    Gui,
    Items,
    Help,
}

const PAGE_KEYS: &str = "main, scripts, items, settings, about";

struct Args {
    mode: Mode,
    page: ui::Page,
    screenshot: Option<PathBuf>,
}

fn parse_args() -> Result<Args, String> {
    let args: Vec<String> = std::env::args().collect();
    let mut mode = Mode::Gui;
    let mut page = ui::Page::Main;
    let mut screenshot = None;
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--items" => mode = Mode::Items,
            "--page" => {
                let Some(p) = args.get(i + 1) else {
                    return Err(format!("--page needs a value ({PAGE_KEYS})"));
                };
                match ui::Page::from_key(p) {
                    Some(pg) => {
                        page = pg;
                        mode = Mode::Gui;
                    }
                    None => return Err(format!("unknown page {p:?}; expected {PAGE_KEYS}")),
                }
                i += 1;
            }
            "--screenshot" => {
                let Some(path) = args.get(i + 1) else {
                    return Err("--screenshot needs an output path (.bmp)".into());
                };
                screenshot = Some(PathBuf::from(path));
                mode = Mode::Gui;
                i += 1;
            }
            "--help" | "-h" => mode = Mode::Help,
            other => return Err(format!("unknown argument {other:?} (try --help)")),
        }
        i += 1;
    }
    Ok(Args {
        mode,
        page,
        screenshot,
    })
}

fn run_gui(start: ui::Page, screenshot: Option<PathBuf>) {
    // The app owns its complete chrome: a borderless, resizable, draggable
    // window with custom minimize / maximize / close drawn in Rust.
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1120.0, 700.0])
            .with_min_inner_size([900.0, 560.0])
            .with_decorations(false)
            .with_resizable(true)
            .with_clamp_size_to_monitor_size(true)
            .with_title("aokihub"),
        centered: true,
        ..Default::default()
    };
    if let Err(e) = eframe::run_native(
        "aokihub",
        options,
        Box::new(move |cc| Ok(Box::new(ui::App::new(cc, start, screenshot)))),
    ) {
        eprintln!("aokihub GUI failed: {e}");
        std::process::exit(1);
    }
}

fn main() {
    let args = match parse_args() {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };

    match args.mode {
        Mode::Gui => run_gui(args.page, args.screenshot),
        Mode::Help => {
            println!("aokihub - Growtopia bot login + Lua scripting");
            println!("  (no arguments) run the egui desktop app");
            println!("  --page <name>  start on a page ({PAGE_KEYS})");
            println!("  --screenshot <path.bmp>  capture the first frame and exit");
            println!("  --items        print the decoded items.dat summary");
            println!();
            println!("Bots log in with GrowID + password or a provider ltoken against");
            println!("the real server_data.php endpoint, then run Lua scripts from scripts/.");
        }
        Mode::Items => {
            let data = include_bytes!("../items.dat");
            let (version, items) = items::parse_items(data).expect("items.dat parse failed");
            println!("items.dat version {} with {} items", version, items.len());
            for it in items.iter().take(5) {
                println!("{}", it.name);
            }
        }
    }
}
