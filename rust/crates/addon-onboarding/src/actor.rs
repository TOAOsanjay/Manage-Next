//! Acting identity: the local OS account name (`pwd.getpwuid` parity).
//!
//! Debug builds only: `MN_ONBOARDING_ACTOR` supplies a synthetic identity so
//! the acceptance suite can exercise several operators — the direct analogue
//! of the Python test entry shim that patches `pwd.getpwuid`, and of the
//! design report's test-only seam discipline. Release builds always read the
//! OS identity; the override does not exist there.

use std::ffi::CStr;

pub fn actor() -> Option<String> {
    #[cfg(debug_assertions)]
    if let Ok(value) = std::env::var("MN_ONBOARDING_ACTOR") {
        if !value.is_empty() {
            return Some(value);
        }
    }
    os_account_name()
}

fn os_account_name() -> Option<String> {
    let uid = unsafe { libc::getuid() };
    let mut buffer = vec![0u8; 16 * 1024];
    let mut entry: libc::passwd = unsafe { std::mem::zeroed() };
    let mut result: *mut libc::passwd = std::ptr::null_mut();
    loop {
        let status = unsafe {
            libc::getpwuid_r(
                uid,
                &mut entry,
                buffer.as_mut_ptr().cast::<libc::c_char>(),
                buffer.len(),
                &mut result,
            )
        };
        match status {
            0 => break,
            libc::ERANGE if buffer.len() < 1024 * 1024 => {
                buffer.resize(buffer.len() * 4, 0);
                continue;
            }
            _ => return None,
        }
    }
    if result.is_null() {
        return None;
    }
    let name = unsafe { CStr::from_ptr((*result).pw_name) };
    Some(name.to_string_lossy().into_owned())
}
