# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

from constant.fix_scene_config import (
    TEST_INTERSECTION_UNIT_GENERAL,
    TEST_SPHERE_HIT_INSIDE,
    TEST_SPHERE_HIT_OUTSIDE,
    TEST_SPHERE_MISS,
    TEST_TRIANGLE_HIT_FRONT,
    TEST_TRIANGLE_HIT_BACK,
    TEST_TRIANGLE_MISS,
    TEST_GROUND_HIT,
    TEST_GROUND_MISS,
)
from mocked_componenet.mock_rtu import MOCK_RTU
from mocked_componenet.mock_sram import MockSRAM
from utils.compute_expected_result import compute_expected_result
from utils.fixed_point import signed16

test_mode = os.environ.get("TEST_MODE", "FIXED")
LANE_EPS = 8

def _unpack_zyx(bits48):
    bits48 = int(bits48) & ((1 << 48) - 1)
    x = signed16(bits48 & 0xFFFF)
    y = signed16((bits48 >> 16) & 0xFFFF)
    z = signed16((bits48 >> 32) & 0xFFFF)
    return (x, y, z)


def _assert_lanes_close(expected, dut_val, eps=LANE_EPS):
    exp = _unpack_zyx(expected)
    got = _unpack_zyx(dut_val)
    for e, g in zip(exp, got):
        assert abs(e - g) <= eps, (exp, got)


async def _reset_dut(dut):
    dut.start.value = 0
    dut.ray_origin.value = 0
    dut.ray_dir.value = 0
    dut.bv_count.value = 0
    dut.sram_data.value = 0
    dut.sram_valid.value = 0
    dut.req_ready.value = 0
    dut.resp_valid.value = 0
    dut.resp_result.value = 0

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


def _assert_full_result(expected, dut):
    assert expected["hit"] == int(dut.hit.value)
    assert expected["hit_ground"] == int(dut.hit_ground.value)
    assert expected["hit_addr"] == int(dut.hit_addr.value)
    _assert_lanes_close(expected["hit_point"], int(dut.hit_point.value))
    _assert_lanes_close(expected["n"], int(dut.n.value))
    assert expected["checker"] == int(dut.checker_bit.value)
    assert expected["hit_flip"] == int(dut.hit_flip.value)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_intersection_unit(dut):
    dut._log.info("Start intersection_unit_test")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, test_mode, TEST_INTERSECTION_UNIT_GENERAL)
    rtu = MOCK_RTU(dut, sram.bv_num, test_mode)
    cocotb.start_soon(sram.run(test_mode))
    ray_origin, ray_dir = await rtu.init_request(
        test_mode, TEST_INTERSECTION_UNIT_GENERAL
    )

    expected_result = compute_expected_result(
        sram.sram, (ray_origin, ray_dir), sram.bv_num
    )

    assert expected_result["hit"] == int(dut.hit.value)
    assert expected_result["hit_ground"] == int(dut.hit_ground.value)
    assert expected_result["hit_addr"] == int(dut.hit_addr.value)
    _assert_lanes_close(expected_result["hit_point"], int(dut.hit_point.value))
    _assert_lanes_close(expected_result["n"], int(dut.n.value))
    assert expected_result["checker"] == int(dut.checker_bit.value)
    assert expected_result["hit_flip"] == int(dut.hit_flip.value)

#--------------------- BASELINE STATE TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_no_bv(dut):
    dut._log.info("Start no_bv")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    dut.bv_count.value = 0
    # Start pulse 
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    # When bv_count == 0, state_q goes directly to S_CHECKOUT 
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 3
    assert int(dut.done.value) == 1

    # state_q ends with S_IDLE 
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0


@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_bv_loop_progression(dut):
    dut._log.info("Start bv_loop_progression")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())

    for bv_count in range(1, 17):
        await _reset_dut(dut)

        dut.bv_count.value = bv_count
        # Start pulse
        dut.start.value = 1
        await ClockCycles(dut.clk, 1)
        dut.start.value = 0

        # state_q starts with S_RTU_LOAD
        await ClockCycles(dut.clk, 1)
        assert int(dut.state_q.value) == 1
        assert int(dut.done.value) == 0

        # For bv_count > 0, state_q remains in the active BV walk while the loop is progressing
        seen_active = False
        for _ in range(bv_count * 76 + 20):
            if int(dut.state_q.value) == 2:
                seen_active = True
            if int(dut.done.value) == 1:
                break
            await ClockCycles(dut.clk, 1)
        assert seen_active

        # Finished processing, state_q == S_CHECKOUT
        assert int(dut.state_q.value) == 3
        assert int(dut.done.value) == 1

        # state_q ends with S_IDLE
        await ClockCycles(dut.clk, 2)
        assert int(dut.state_q.value) == 0

#--------------------- SPHERE TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_sphere_hit_outside(dut):
    dut._log.info("Start sphere_hit_outside")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_SPHERE_HIT_OUTSIDE)
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    cocotb.start_soon(sram.run("FIXED"))
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_SPHERE_HIT_OUTSIDE)
    expected_result = compute_expected_result(
        sram.sram, (ray_origin, ray_dir), sram.bv_num
    )

    assert expected_result["hit"] == int(dut.hit.value)
    assert expected_result["hit_ground"] == int(dut.hit_ground.value)
    assert expected_result["hit_addr"] == int(dut.hit_addr.value)
    _assert_lanes_close(expected_result["hit_point"], int(dut.hit_point.value))
    _assert_lanes_close(expected_result["n"], int(dut.n.value))
    assert expected_result["checker"] == int(dut.checker_bit.value)
    assert expected_result["hit_flip"] == int(dut.hit_flip.value)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_sphere_hit_inside(dut):
    dut._log.info("Start sphere_hit_inside")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_SPHERE_HIT_INSIDE)
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    cocotb.start_soon(sram.run("FIXED"))
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_SPHERE_HIT_INSIDE)
    expected_result = compute_expected_result(
        sram.sram, (ray_origin, ray_dir), sram.bv_num
    )

    assert expected_result["hit"] == int(dut.hit.value)
    assert expected_result["hit_ground"] == int(dut.hit_ground.value)
    assert expected_result["hit_addr"] == int(dut.hit_addr.value)
    _assert_lanes_close(expected_result["hit_point"], int(dut.hit_point.value))
    _assert_lanes_close(expected_result["n"], int(dut.n.value))
    assert expected_result["checker"] == int(dut.checker_bit.value)
    assert expected_result["hit_flip"] == int(dut.hit_flip.value)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_sphere_miss(dut):
    dut._log.info("Start sphere_miss")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_SPHERE_MISS)
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    cocotb.start_soon(sram.run("FIXED"))
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_SPHERE_MISS)
    expected_result = compute_expected_result(
        sram.sram, (ray_origin, ray_dir), sram.bv_num
    )

    assert expected_result["hit"] == int(dut.hit.value)
    assert expected_result["hit_ground"] == int(dut.hit_ground.value)
    assert expected_result["hit_addr"] == int(dut.hit_addr.value)
    _assert_lanes_close(expected_result["hit_point"], int(dut.hit_point.value))
    _assert_lanes_close(expected_result["n"], int(dut.n.value))
    assert expected_result["checker"] == int(dut.checker_bit.value)
    assert expected_result["hit_flip"] == int(dut.hit_flip.value)

#--------------------- TRIANGLE TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_triangle_hit_front(dut):
    dut._log.info("Start triangle_hit_front")
    clock = Clock(dut.clk, 10, unit="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_TRIANGLE_HIT_FRONT)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_TRIANGLE_HIT_FRONT)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    # 66 + 60 + 40 + 90 = 256 cycles for a front hit
    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(256):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results  
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)


@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_triangle_hit_back(dut):
    dut._log.info("Start triangle_hit_back")
    clock = Clock(dut.clk, 10, unit="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_TRIANGLE_HIT_BACK)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_TRIANGLE_HIT_BACK)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    # 66 + 66 + 43 + 90 = 265 cycles for a back hit
    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(265):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)
       
    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results  
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)


@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_triangle_miss(dut):
    dut._log.info("Start triangle_miss")
    clock = Clock(dut.clk, 10, unit="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    # Build triangle scene with one BV
    sram = MockSRAM(dut, "FIXED", TEST_TRIANGLE_MISS)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_TRIANGLE_MISS)

    # Miss ray: no hit, no ground fallback.
    
    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0
    
    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    # 66, fails stage 1's slid_s^2 > 225 check 
    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(66):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results  
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)


#--------------------- GROUND TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_ground_hit(dut):
    dut._log.info("Start ground_hit")
    clock = Clock(dut.clk, 10, unit="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_GROUND_HIT)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_GROUND_HIT)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(256):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)


@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_ground_miss(dut):
    dut._log.info("Start ground_miss")
    clock = Clock(dut.clk, 10, unit="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_GROUND_MISS)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_GROUND_MISS)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(256):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)


#--------------------- BEST HIT TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_closest_wins(dut):
    dut._log.info("Start closest_wins")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_multi_bv(dut):
    dut._log.info("Start multi_bv")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_object_on_surface(dut):
    dut._log.info("Start object_on_surface")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)