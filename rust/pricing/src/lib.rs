use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

const MAX_CANDIDATES: usize = 8;

/// Return the best discount in cents and its bitmask over the sorted input.
#[pyfunction]
fn select_stack(values: Vec<i64>, headroom: i64) -> PyResult<(i64, usize)> {
    if values.len() > MAX_CANDIDATES
        || values
            .iter()
            .any(|v| v.unsigned_abs() > i64::MAX as u64 / 8)
    {
        return Err(PyValueError::new_err(
            "promotion stack exceeds native limits",
        ));
    }

    let mut sums = [0; 1 << MAX_CANDIDATES];
    let (mut best, mut best_mask) = (0, 0usize);
    for mask in 1usize..(1 << values.len()) {
        let bit = mask.trailing_zeros() as usize;
        let sum = sums[mask & (mask - 1)] + values[bit];
        sums[mask] = sum;
        if sum <= headroom
            && (sum > best || (sum == best && mask.count_ones() < best_mask.count_ones()))
        {
            best = sum;
            best_mask = mask;
        }
    }
    Ok((best, best_mask))
}

#[pymodule]
fn orders_pricing_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(select_stack, module)?)?;
    Ok(())
}
