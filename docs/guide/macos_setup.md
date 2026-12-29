# macOS setup

Bootstrapping an Airbreak Plus build environment on macOS. Note that this guide was tested on macOS 27.2.1.

After this guide you'll have the toolchain ready and the repo cloned.

From there, continue with the quickstart for the target platform:

- [Air10 Quickstart](quickstart.md)
- [Air11 Quickstart](as11/quickstart.md)

## Contents

- [Install Homebrew and toolchain](#install-homebrew-and-toolchain)
- [Clone the repository](#clone-the-repository)
- [Python packages](#python-packages)
- [Next](#next)

## Install Homebrew and Toolchain

Open Terminal.app. If you don't already have the Homebrew package manager installed, follow the instructions on [the Homebrew website](https://brew.sh). 

As of this writing, the command is:
```zsh
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```
If you don't already have them installed, Homebrew will automatically install the Xcode command line tools from Apple. These tools are necessary to build software that Homebrew provides.

Once Homebrew is installed, you can install the dependencies that Airbreak Plus requires, including a newer version of make, openocd, the gcc toolchain, and optionally a newer python with python-tk for Airbreaker.

```zsh
brew install make arm-none-eabi-gcc open-ocd
brew install python3 python-tk # Optional; required only for [Airbreaker](airbreaker.md)
echo 'PATH="/opt/homebrew/opt/make/libexec/gnubin:$PATH"' >> ~/.zshrc 
source ~/.zshrc
```

## Clone the repository

```bash
mkdir -p ~/git
cd ~/git
git clone https://github.com/m-kozlowski/airbreak-plus
cd airbreak-plus
```

## Python packages

The Python tools need a few packages, depending on what you connect
to. Install them in a virtual environment in the repository root, and
activate it in every terminal where you use Airbreak:

```zsh
python3 -m venv venv
source venv/bin/activate
```

| Use | Command |
|---|---|
| Building Air11 firmware | `python3 -m pip install cryptography` |
| Air11 over Bluetooth | `python3 -m pip install bleak cryptography` |
| AirMini over Bluetooth | `python3 -m pip install cryptography pyobjc-framework-IOBluetooth` |
| Air10 UART or an Air11 SLCAN adapter | `python3 -m pip install pyserial` |

For the OpenOCD console, also install a Telnet client with
`brew install telnet`.

## Next

- [Air10 Quickstart](quickstart.md)
- [Air11 Quickstart](as11/quickstart.md)